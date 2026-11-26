"""ADR-024 seam: history size, Step cap and cancellation of a For-Each."""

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

from agentflow_execution import ExecutionResult, ExecutionStatus
from agentflow_llm import MockProvider
from worker.registry import NodeContext, NodeResult, default_registry
from worker.store import StepStatus

pytestmark = pytest.mark.anyio

TEMPORAL_HISTORY_LIMIT = 51_200


@pytest.fixture
async def harness() -> AsyncIterator[Harness]:
    store = InMemoryExecutionStore()
    async with (
        await WorkflowEnvironment.start_time_skipping(
            data_converter=pydantic_data_converter
        ) as env,
        running_worker(env.client, store, default_registry(MockProvider)) as h,
    ):
        yield h


async def settled(handle: Any) -> Any:  # noqa: ANN401
    """The result of a long run: the server's long poll can return empty while it is working."""
    while True:
        try:
            return await asyncio.wait_for(handle.result(), timeout=240)
        except RuntimeError:  # "No completion event found": poll again
            continue


def chain(length: int) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    nodes = [node(f"n{i}", "action.transform", {"expression": "item"}) for i in range(length)]
    return nodes, [edge(f"n{i}", f"n{i + 1}") for i in range(length - 1)]


def loop_graph(body_length: int, **config: Any) -> dict[str, Any]:  # noqa: ANN401
    nodes, edges = chain(body_length)
    loop = node(
        "loop",
        "control.for_each",
        {
            "items": "{{ payload.items }}",
            "max_items": 100,
            "body": {"nodes": nodes, "edges": edges},
            **config,
        },
    )
    return graph([trigger(), loop], [edge("start", "loop")])


async def test_a_maximum_size_for_each_stays_under_the_history_limit(harness: Harness) -> None:
    request = harness.request(
        loop_graph(8, concurrency=5), trigger_input={"items": list(range(100))}
    )
    handle = await harness.start(request)

    result = await settled(handle)

    assert result.status == ExecutionStatus.COMPLETED
    assert result.output["loop"]["count"] == 100
    history = await harness.client.get_workflow_handle(
        f"execution-{request.execution_id}", result_type=ExecutionResult
    ).fetch_history()
    assert 800 * 3 < len(history.events) < TEMPORAL_HISTORY_LIMIT


async def test_more_steps_than_the_cap_fail_with_execution_too_large_before_the_limit(
    harness: Harness,
) -> None:
    # 100 items x 11 body nodes would be 1,100 Steps: refused once 1,000 have started
    request = harness.request(
        loop_graph(11, concurrency=1), trigger_input={"items": list(range(100))}
    )
    handle = await harness.start(request)

    with pytest.raises(WorkflowFailureError):
        await settled(handle)

    error = harness.store.errors[request.execution_id] or {}
    assert error["type"] == "ExecutionTooLarge"
    description = await handle.describe()
    assert description.history_length < TEMPORAL_HISTORY_LIMIT


async def test_cancelling_closes_every_running_iteration_cancelled(harness: Harness) -> None:
    running: list[int] = []

    async def hang(ctx: NodeContext) -> NodeResult:
        running.append(int(ctx.item))
        await asyncio.sleep(3600)
        return NodeResult(output={})

    harness.registry.register("action.transform", hang)
    request = harness.request(
        loop_graph(1, concurrency=3), trigger_input={"items": [0, 1, 2, 3, 4, 5]}
    )
    handle = await harness.start(request)
    while len(running) < 3:
        await asyncio.sleep(0.05)

    await handle.cancel()
    with pytest.raises(WorkflowFailureError):
        await handle.result()

    store = harness.store
    assert store.statuses[request.execution_id] is ExecutionStatus.CANCELLED
    statuses = store.step_statuses(request.execution_id)
    assert [statuses[f"loop[{i}]/n0"] for i in range(3)] == [StepStatus.CANCELLED] * 3
    assert statuses["loop"] is StepStatus.CANCELLED
    assert "loop[3]/n0" not in statuses  # never started
