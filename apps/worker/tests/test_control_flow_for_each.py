"""ADR-024 seam: For-Each through the real workflow (time-skipping Temporal)."""

import asyncio
from collections.abc import AsyncIterator
from typing import Any

import pytest
from execution_support import (
    Harness,
    InMemoryExecutionStore,
    edge,
    graph,
    node,
    running_worker,
    trigger,
)
from temporalio.client import WorkflowFailureError
from temporalio.contrib.pydantic import pydantic_data_converter
from temporalio.testing import WorkflowEnvironment

from agentflow_execution import ErrorType, ExecutionStatus
from agentflow_llm import MockProvider
from worker.errors import NodeExecutionError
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


def body_node(node_id: str = "b1", expression: str = "item") -> dict[str, Any]:
    return node(node_id, "action.transform", {"expression": expression})


def loop(
    body_nodes: list[dict[str, Any]] | None = None,
    body_edges: list[dict[str, Any]] | None = None,
    node_id: str = "loop",
    **config: Any,  # noqa: ANN401
) -> dict[str, Any]:
    return node(
        node_id,
        "control.for_each",
        {
            "items": "{{ payload.items }}",
            "body": {"nodes": body_nodes or [body_node()], "edges": body_edges or []},
            **config,
        },
    )


def run_graph(*nodes: dict[str, Any]) -> dict[str, Any]:
    return graph([trigger(), *nodes], [edge("start", nodes[0]["id"])])


class Items:
    """A body handler that records every item it saw and can delay or fail by item."""

    def __init__(self, *, delays: dict[int, float] | None = None, fail_on: int | None = None):
        self.delays = delays or {}
        self.fail_on = fail_on
        self.started: list[int] = []
        self.finished: list[int] = []
        self.active = 0
        self.max_active = 0

    async def __call__(self, ctx: NodeContext) -> NodeResult:
        n = int(ctx.item)
        self.started.append(n)
        self.active += 1
        self.max_active = max(self.max_active, self.active)
        try:
            await asyncio.sleep(self.delays.get(n, 0.0))
            if n == self.fail_on:
                raise NodeExecutionError(ErrorType.TOOL_FAILED, f"item {n} exploded")
            self.finished.append(n)
            return NodeResult(output={"n": n})
        finally:
            self.active -= 1


async def test_item_is_available_in_the_body_and_results_hold_the_exit_outputs(
    harness: Harness,
) -> None:
    definition = run_graph(loop([body_node("b1", "item.x * 2")]))

    request, result = await harness.run(
        definition, trigger_input={"items": [{"x": 1}, {"x": 2}, {"x": 3}]}
    )

    assert result.output == {
        "loop": {"results": [{"value": 2}, {"value": 4}, {"value": 6}], "count": 3, "failed": 0}
    }
    store = harness.store
    first = store.steps[(request.execution_id, "loop[0]/b1", 1)]
    parent = store.step_ids[(request.execution_id, "loop")]
    assert (first.details or {})["parent_step_id"] == str(parent)
    assert (first.details or {})["iteration_index"] == 0
    assert (first.details or {})["iteration_total"] == 3


async def test_more_items_than_the_default_max_items_fail_before_any_item_runs(
    harness: Harness,
) -> None:
    handler = Items()
    harness.registry.register("action.transform", handler)
    request = harness.request(run_graph(loop()), trigger_input={"items": list(range(21))})
    handle = await harness.start(request)

    with pytest.raises(WorkflowFailureError):
        await handle.result()

    store = harness.store
    assert handler.started == []
    assert (store.errors[request.execution_id] or {})["type"] == "ForEachTooManyItems"
    assert store.step_statuses(request.execution_id)["loop"] is StepStatus.FAILED


async def test_items_that_are_not_a_list_fail_with_a_typed_error(harness: Harness) -> None:
    request = harness.request(run_graph(loop()), trigger_input={"items": "nope"})
    handle = await harness.start(request)

    with pytest.raises(WorkflowFailureError):
        await handle.result()

    assert (harness.store.errors[request.execution_id] or {})["type"] == "ForEachInvalidItems"


async def test_results_keep_input_order_with_concurrency_five_and_out_of_order_completion(
    harness: Harness,
) -> None:
    handler = Items(delays={0: 1.0, 1: 0.85, 2: 0.7, 3: 0.55, 4: 0.4})
    harness.registry.register("action.transform", handler)

    _, result = await harness.run(
        run_graph(loop(concurrency=5)), trigger_input={"items": [0, 1, 2, 3, 4]}
    )

    assert handler.finished == [4, 3, 2, 1, 0]  # completion order was reversed
    assert result.output["loop"]["results"] == [{"n": n} for n in range(5)]
    assert handler.max_active == 5


async def test_concurrency_one_dispatches_items_in_index_order_one_at_a_time(
    harness: Harness,
) -> None:
    handler = Items()
    harness.registry.register("action.transform", handler)

    await harness.run(run_graph(loop()), trigger_input={"items": [3, 1, 2]})

    assert handler.started == [3, 1, 2]
    assert handler.max_active == 1


async def test_fail_fast_stops_the_remaining_items_and_fails_the_execution(
    harness: Harness,
) -> None:
    handler = Items(fail_on=2)
    harness.registry.register("action.transform", handler)
    request = harness.request(run_graph(loop()), trigger_input={"items": [0, 1, 2, 3, 4, 5]})
    handle = await harness.start(request)

    with pytest.raises(WorkflowFailureError):
        await handle.result()

    store = harness.store
    assert handler.started == [0, 1, 2]  # 3, 4 and 5 never started
    error = store.errors[request.execution_id] or {}
    assert error["type"] == "ToolFailed"
    assert "item 2 failed" in error["message"]
    statuses = store.step_statuses(request.execution_id)
    assert statuses["loop"] is StepStatus.FAILED
    assert statuses["loop[2]/b1"] is StepStatus.FAILED


async def test_fail_fast_cancels_the_iterations_that_are_still_running(harness: Harness) -> None:
    handler = Items(delays={0: 5.0, 1: 5.0, 2: 0.2}, fail_on=2)
    harness.registry.register("action.transform", handler)
    request = harness.request(
        run_graph(loop(concurrency=3)), trigger_input={"items": [0, 1, 2, 3]}
    )
    handle = await harness.start(request)

    with pytest.raises(WorkflowFailureError):
        await asyncio.wait_for(handle.result(), timeout=60)

    statuses = harness.store.step_statuses(request.execution_id)
    assert statuses["loop[2]/b1"] is StepStatus.FAILED
    assert statuses["loop[0]/b1"] is StepStatus.CANCELLED
    assert statuses["loop[1]/b1"] is StepStatus.CANCELLED
    assert "loop[3]/b1" not in statuses


async def test_continue_completes_with_the_failures_listed_in_results(harness: Harness) -> None:
    handler = Items(fail_on=1)
    harness.registry.register("action.transform", handler)

    request, result = await harness.run(
        run_graph(loop(on_item_failure="continue")), trigger_input={"items": [0, 1, 2]}
    )

    assert result.status == ExecutionStatus.COMPLETED
    loop_output = result.output["loop"]
    assert loop_output["failed"] == 1
    assert loop_output["count"] == 3
    assert loop_output["results"][0] == {"n": 0}
    assert loop_output["results"][1]["error"]["type"] == "ToolFailed"
    assert loop_output["results"][2] == {"n": 2}
    statuses = harness.store.step_statuses(request.execution_id)
    assert (statuses["loop"], statuses["loop[1]/b1"]) == (StepStatus.COMPLETED, StepStatus.FAILED)


async def test_the_total_body_execution_cap_is_enforced_across_nesting(harness: Harness) -> None:
    inner = loop([body_node("leaf", "1")], node_id="inner", items="{{ item.cols }}")
    outer = loop([inner], node_id="outer", items="{{ payload.rows }}")
    rows = [{"cols": list(range(15))} for _ in range(15)]  # 15 + 15 * 15 = 240 body executions
    request = harness.request(run_graph(outer), trigger_input={"rows": rows})
    handle = await harness.start(request)

    with pytest.raises(WorkflowFailureError):
        await asyncio.wait_for(handle.result(), timeout=120)

    assert (harness.store.errors[request.execution_id] or {})["type"] == "ExecutionTooLarge"


async def test_a_branch_inside_a_body_skips_unchosen_body_steps_per_iteration(
    harness: Harness,
) -> None:
    body = [
        node(
            "pick",
            "condition.branch",
            {"cases": [{"name": "big", "expression": "item > 1"}]},
        ),
        body_node("hi", "1"),
        body_node("lo", "2"),
        node("merge", "control.join", {"policy": "any"}),  # one exit: the arms meet in a Join
    ]
    edges = [
        edge("pick", "hi", "big"),
        edge("pick", "lo", "else"),
        edge("hi", "merge"),
        edge("lo", "merge"),
    ]

    request, result = await harness.run(
        run_graph(loop(body, edges)), trigger_input={"items": [0, 5]}
    )

    assert result.status == ExecutionStatus.COMPLETED
    statuses = harness.store.step_statuses(request.execution_id)
    assert statuses["loop[0]/lo"] is StepStatus.COMPLETED
    assert statuses["loop[0]/hi"] is StepStatus.SKIPPED
    assert statuses["loop[1]/hi"] is StepStatus.COMPLETED
