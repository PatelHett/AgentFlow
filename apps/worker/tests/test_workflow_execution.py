"""Seam 1: workflow logic on Temporal's in-process time-skipping test environment (no Docker)."""

import asyncio
import threading
from collections.abc import AsyncIterator
from typing import Any

import pytest
from execution_support import (
    Harness,
    InMemoryExecutionStore,
    edge,
    graph,
    linear,
    node,
    running_worker,
    trigger,
)
from temporalio.client import WorkflowFailureError
from temporalio.contrib.pydantic import pydantic_data_converter
from temporalio.exceptions import CancelledError
from temporalio.testing import WorkflowEnvironment

from agentflow_execution import (
    STATUS_QUERY_NAME,
    ExecutionStatus,
    SignalMessage,
    signal_execution,
    start_execution,
    workflow_id_for,
)
from agentflow_llm import MockProvider
from worker.errors import TransientError
from worker.registry import NodeContext, NodeResult, default_registry
from worker.store import StepStatus

pytestmark = pytest.mark.anyio


@pytest.fixture
async def provider() -> MockProvider:
    return MockProvider()


@pytest.fixture
async def harness(provider: MockProvider) -> AsyncIterator[Harness]:
    store = InMemoryExecutionStore()
    async with (
        await WorkflowEnvironment.start_time_skipping(
            data_converter=pydantic_data_converter
        ) as env,
        running_worker(env.client, store, default_registry(lambda: provider)) as h,
    ):
        yield h


async def test_successful_execution_follows_the_graph_and_takes_the_true_branch(
    harness: Harness,
) -> None:
    definition = graph(
        [
            trigger(),
            node("double", "action.transform", {"expression": "input.n * 2"}),
            node("big", "condition.branch", {"expression": "value > 5"}),
            node("on_true", "action.transform", {"expression": "value + 1"}),
            node("on_false", "action.transform", {"expression": "value - 1"}),
        ],
        [
            edge("start", "double"),
            edge("double", "big"),
            edge("big", "on_true", "true"),
            edge("big", "on_false", "false"),
        ],
    )

    request, result = await harness.run(definition, trigger_input={"n": 3})

    assert result.status == ExecutionStatus.COMPLETED
    assert result.output == {"on_true": {"value": 7}}
    store = harness.store
    assert store.statuses[request.execution_id] is ExecutionStatus.COMPLETED
    assert store.step_statuses(request.execution_id) == {
        "start": StepStatus.COMPLETED,
        "double": StepStatus.COMPLETED,
        "big": StepStatus.COMPLETED,
        "on_true": StepStatus.COMPLETED,
        "on_false": StepStatus.SKIPPED,
    }
    assert request.execution_id in store.run_ids


async def test_an_agent_node_reasons_through_the_llm_inside_an_activity(
    harness: Harness, provider: MockProvider
) -> None:
    provider.enqueue(
        '{"action": "final", "output": {"summary": "three items"}}',
        prompt_tokens=12,
        completion_tokens=5,
    )
    definition = linear(node("summarize", "agent.llm", {"prompt": "Summarize the input"}))

    request, result = await harness.run(definition, trigger_input={"items": [1, 2, 3]})

    assert result.output == {"summarize": {"summary": "three items"}}
    step = harness.store.steps[(request.execution_id, "summarize", 1)]
    assert step.status is StepStatus.COMPLETED
    assert step.details is not None
    assert (step.details["llm_calls"], step.details["prompt_tokens"]) == (1, 12)
    assert "Summarize the input" in provider.requests[0].messages[1].content


async def test_an_agent_step_records_the_model_it_was_configured_with(
    harness: Harness, provider: MockProvider
) -> None:
    provider.enqueue('{"action": "final", "output": {"summary": "x"}}')
    definition = linear(node("ask", "agent.llm", {"prompt": "hi", "model": "gpt-test"}))

    request, _ = await harness.run(definition, trigger_input={})

    step = harness.store.steps[(request.execution_id, "ask", 1)]
    assert step.details is not None and step.details["model"] == "gpt-test"


@pytest.mark.parametrize(
    ("unsupported", "type_name"),
    [
        (
            node("call", "action.http", {"method": "GET", "url": "https://example.com"}),
            "action.http",
        ),
    ],
)
async def test_unsupported_node_types_fail_the_execution_with_a_typed_error(
    harness: Harness, unsupported: dict[str, object], type_name: str
) -> None:
    request = harness.request(
        linear(node("first", "action.transform", {"expression": "1"}), unsupported)
    )

    with pytest.raises(WorkflowFailureError):
        await (await harness.start(request)).result()

    store = harness.store
    assert store.statuses[request.execution_id] is ExecutionStatus.FAILED
    error = store.errors[request.execution_id] or {}
    assert error["type"] == "UnsupportedNodeType"
    assert type_name in error["message"]
    assert store.steps == {}  # failed before running anything: no half-executed workflow


async def test_an_invalid_workflow_version_is_refused_before_running(harness: Harness) -> None:
    no_trigger = graph([node("lonely", "action.transform", {"expression": "1"})], [])
    request = harness.request(no_trigger)

    with pytest.raises(WorkflowFailureError):
        await (await harness.start(request)).result()

    store = harness.store
    assert store.statuses[request.execution_id] is ExecutionStatus.FAILED
    assert (store.errors[request.execution_id] or {})["type"] == "WorkflowInvalid"
    assert store.steps == {}


class Flaky:
    """A handler that fails ``failures`` times (a transient error), then succeeds."""

    def __init__(self, failures: int) -> None:
        self.failures = failures
        self.calls = 0

    async def __call__(self, ctx: NodeContext) -> NodeResult:
        self.calls += 1
        if self.calls <= self.failures:
            raise ConnectionError("upstream temporarily unavailable")
        return NodeResult(output={"value": self.calls})


def flaky_node(max_attempts: int) -> dict[str, object]:
    return node(
        "flaky",
        "action.transform",
        {"expression": "1"},
        max_attempts=max_attempts,
        retry_backoff_seconds=1,
    )


class Hang:
    """A handler that never finishes on its own (a stuck call to something external)."""

    def __init__(self) -> None:
        self.calls = 0

    async def __call__(self, ctx: NodeContext) -> NodeResult:
        self.calls += 1
        await asyncio.sleep(3600)
        return NodeResult(output={})


async def test_an_activity_that_exceeds_its_timeout_is_retried_then_fails_typed(
    harness: Harness,
) -> None:
    hang = Hang()
    harness.registry.register("action.transform", hang)
    definition = linear(
        node("slow", "action.transform", {"expression": "1"}, timeout_seconds=1, max_attempts=2)
    )
    request = harness.request(definition)

    with pytest.raises(WorkflowFailureError):
        await (await harness.start(request)).result()

    store = harness.store
    assert hang.calls == 2
    assert store.statuses[request.execution_id] is ExecutionStatus.FAILED
    assert (store.errors[request.execution_id] or {})["type"] == "ActivityTimeout"
    assert store.step_statuses(request.execution_id)["slow"] is StepStatus.FAILED


async def test_cancelling_a_running_execution_stops_it_and_records_cancelled(
    harness: Harness,
) -> None:
    hang = Hang()
    harness.registry.register("action.transform", hang)
    request = harness.request(linear(node("slow", "action.transform", {"expression": "1"})))
    handle = await harness.start(request)
    while hang.calls == 0:
        await asyncio.sleep(0.05)

    await handle.cancel()

    with pytest.raises(WorkflowFailureError) as raised:
        await handle.result()
    assert isinstance(raised.value.cause, CancelledError)
    store = harness.store
    assert store.statuses[request.execution_id] is ExecutionStatus.CANCELLED
    assert store.step_statuses(request.execution_id)["slow"] is StepStatus.CANCELLED


class Gate:
    """A handler that waits until the test opens it, so a run can be observed mid-flight."""

    def __init__(self) -> None:
        self.calls = 0
        self.open = asyncio.Event()

    async def __call__(self, ctx: NodeContext) -> NodeResult:
        self.calls += 1
        await self.open.wait()
        return NodeResult(output={"value": 1})


async def test_signals_are_received_once_each_even_when_redelivered(harness: Harness) -> None:
    gate = Gate()
    harness.registry.register("action.transform", gate)
    request = harness.request(linear(node("wait", "action.transform", {"expression": "1"})))
    handle = await harness.start(request)
    while gate.calls == 0:
        await asyncio.sleep(0.05)

    await signal_execution(harness.client, handle.id, SignalMessage(signal_id="s1", name="nudge"))
    await signal_execution(harness.client, handle.id, SignalMessage(signal_id="s1", name="nudge"))
    await signal_execution(harness.client, handle.id, SignalMessage(signal_id="s2", name="other"))
    assert await handle.query(STATUS_QUERY_NAME) == "RUNNING"
    gate.open.set()

    result = await handle.result()
    assert result.status == ExecutionStatus.COMPLETED
    assert result.signals_received == ["nudge", "other"]


async def test_the_same_execution_can_never_be_started_twice(harness: Harness) -> None:
    counter = Flaky(failures=0)
    harness.registry.register("action.transform", counter)
    request = harness.request(linear(node("once", "action.transform", {"expression": "1"})))
    first = await start_execution(harness.client, request, task_queue=harness.task_queue)
    await harness.client.get_workflow_handle(first.workflow_id).result()

    again = await start_execution(harness.client, request, task_queue=harness.task_queue)

    assert not first.already_started
    assert again.already_started
    assert counter.calls == 1
    assert first.workflow_id == workflow_id_for(request.execution_id)


async def test_the_whole_execution_has_a_timeout(harness: Harness) -> None:
    harness.registry.register("action.transform", Hang())
    definition = linear(node("slow", "action.transform", {"expression": "1"}, timeout_seconds=3600))
    request = harness.request(definition, timeout_seconds=2)

    with pytest.raises(WorkflowFailureError):
        await (await harness.start(request)).result()

    store = harness.store
    assert store.statuses[request.execution_id] is ExecutionStatus.FAILED
    assert (store.errors[request.execution_id] or {})["type"] == "ExecutionTimeout"
    assert store.step_statuses(request.execution_id)["slow"] is StepStatus.FAILED


async def test_a_failing_activity_is_retried_per_the_node_retry_policy(harness: Harness) -> None:
    flaky = Flaky(failures=2)
    harness.registry.register("action.transform", flaky)

    request, result = await harness.run(linear(flaky_node(max_attempts=3)))

    assert result.status == ExecutionStatus.COMPLETED
    assert flaky.calls == 3
    steps = harness.store.steps
    assert [steps[(request.execution_id, "flaky", n)].status for n in (1, 2, 3)] == [
        StepStatus.FAILED,
        StepStatus.FAILED,
        StepStatus.COMPLETED,
    ]


async def test_retries_are_bounded_and_exhaustion_fails_the_execution(harness: Harness) -> None:
    flaky = Flaky(failures=99)
    harness.registry.register("action.transform", flaky)
    request = harness.request(linear(flaky_node(max_attempts=2)))

    with pytest.raises(WorkflowFailureError):
        await (await harness.start(request)).result()

    assert flaky.calls == 2
    store = harness.store
    assert store.statuses[request.execution_id] is ExecutionStatus.FAILED
    assert (store.errors[request.execution_id] or {})["type"] == "ActivityFailed"
    assert store.step_statuses(request.execution_id)["flaky"] is StepStatus.FAILED


async def test_an_unclassified_exception_is_a_bug_and_is_not_retried(harness: Harness) -> None:
    calls = 0

    async def buggy(ctx: NodeContext) -> NodeResult:
        nonlocal calls
        calls += 1
        raise KeyError("programming error")

    harness.registry.register("action.transform", buggy)
    request = harness.request(linear(flaky_node(max_attempts=3)))

    with pytest.raises(WorkflowFailureError):
        await (await harness.start(request)).result()

    assert calls == 1
    store = harness.store
    assert store.statuses[request.execution_id] is ExecutionStatus.FAILED
    assert (store.errors[request.execution_id] or {})["type"] == "ActivityFailed"
    assert store.step_statuses(request.execution_id)["flaky"] is StepStatus.FAILED


async def test_an_explicitly_transient_error_is_retried(harness: Harness) -> None:
    calls = 0

    async def transient(ctx: NodeContext) -> NodeResult:
        nonlocal calls
        calls += 1
        if calls == 1:
            raise TransientError("rate limited")
        return NodeResult(output={"ok": True})

    harness.registry.register("action.transform", transient)

    _, result = await harness.run(linear(flaky_node(max_attempts=3)))

    assert result.status == ExecutionStatus.COMPLETED
    assert calls == 2


async def test_an_oversized_node_output_fails_the_execution_instead_of_hanging(
    harness: Harness,
) -> None:
    async def huge(ctx: NodeContext) -> NodeResult:
        return NodeResult(output={"text": "x" * 3_000_000})

    harness.registry.register("action.transform", huge)
    request = harness.request(linear(flaky_node(max_attempts=3)))

    with pytest.raises(WorkflowFailureError):
        await asyncio.wait_for((await harness.start(request)).result(), timeout=60)

    store = harness.store
    assert store.statuses[request.execution_id] is ExecutionStatus.FAILED
    assert (store.errors[request.execution_id] or {})["type"] == "PayloadTooLarge"
    assert store.step_statuses(request.execution_id)["flaky"] is StepStatus.FAILED
    assert store.attempts(request.execution_id, "flaky") == 1


async def test_upstream_outputs_that_together_exceed_the_cap_fail_the_next_node(
    harness: Harness,
) -> None:
    async def big(ctx: NodeContext) -> NodeResult:
        return NodeResult(output={"text": "x" * 300_000})

    harness.registry.register("action.transform", big)
    definition = graph(
        [
            trigger(),
            node("a", "action.transform", {"expression": "1"}),
            node("b", "action.transform", {"expression": "1"}),
            node("join", "control.join", {"policy": "all"}),  # ADR-024: convergence needs a Join
        ],
        [edge("start", "a"), edge("start", "b"), edge("a", "join"), edge("b", "join")],
    )
    request = harness.request(definition)

    with pytest.raises(WorkflowFailureError):
        await asyncio.wait_for((await harness.start(request)).result(), timeout=60)

    store = harness.store
    assert (store.errors[request.execution_id] or {})["type"] == "PayloadTooLarge"
    assert store.statuses[request.execution_id] is ExecutionStatus.FAILED


async def test_cancelling_while_the_execution_is_beginning_still_ends_cancelled(
    harness: Harness,
) -> None:
    entered, release = threading.Event(), threading.Event()
    begin = harness.store.mark_running

    def slow_begin(*args: Any) -> ExecutionStatus:  # noqa: ANN401
        entered.set()
        release.wait(timeout=30)
        return begin(*args)

    harness.store.mark_running = slow_begin  # type: ignore[method-assign,assignment]
    request = harness.request(linear(node("n", "action.transform", {"expression": "1"})))
    handle = await harness.start(request)
    assert await asyncio.to_thread(entered.wait, 30)

    await handle.cancel()
    try:
        with pytest.raises(WorkflowFailureError):
            await asyncio.wait_for(handle.result(), timeout=30)
    finally:
        release.set()  # the blocked BEGIN finishes only afterwards: it must not revive the row

    store = harness.store
    assert store.statuses[request.execution_id] is ExecutionStatus.CANCELLED
    assert (store.errors[request.execution_id] or {})["type"] == "ExecutionCancelled"
