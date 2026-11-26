"""ADR-024: deterministic scheduling. Histories of Branch, Join and For-Each executions replay on
the current workflow, and two runs of the same plan issue the same command sequence.

Histories named ``adr024-*.json`` in ``histories/`` were recorded by ``record_histories`` below
(``RECORD_HISTORIES=1 uv run pytest apps/worker/tests/replay/test_replay_control_flow.py -k record``)
and are replayed by ``test_replay.py`` together with all the older ones.
"""

import json
import os
import pathlib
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
from temporalio.client import WorkflowHistory
from temporalio.contrib.pydantic import pydantic_data_converter
from temporalio.testing import WorkflowEnvironment
from temporalio.worker import Replayer

from agentflow_execution import ExecutionResult
from agentflow_llm import MockProvider
from worker.registry import default_registry
from worker.workflows.execution import ExecutionWorkflow

pytestmark = pytest.mark.anyio

HISTORIES = pathlib.Path(__file__).parent / "histories"


def tf(node_id: str, expression: str = "1") -> dict[str, Any]:
    return node(node_id, "action.transform", {"expression": expression})


def fan_join() -> dict[str, Any]:
    return graph(
        [trigger(), tf("b"), tf("a"), tf("c"), node("j", "control.join", {"policy": "all"})],
        [
            edge("start", "b"),
            edge("start", "a"),
            edge("start", "c"),
            edge("a", "j"),
            edge("b", "j"),
            edge("c", "j"),
        ],
    )


def for_each_graph() -> dict[str, Any]:
    loop = node(
        "loop",
        "control.for_each",
        {
            "items": "{{ payload.items }}",
            "concurrency": 3,
            "body": {"nodes": [tf("b1", "item * 2")], "edges": []},
        },
    )
    return graph([trigger(), loop], [edge("start", "loop")])


def branch_graph() -> dict[str, Any]:
    branch = node(
        "br", "condition.branch", {"cases": [{"name": "big", "expression": "input.n > 5"}]}
    )
    return graph(
        [trigger(), branch, tf("x"), tf("y")],
        [edge("start", "br"), edge("br", "x", "big"), edge("br", "y", "else")],
    )


SCENARIOS: dict[str, tuple[dict[str, Any], dict[str, Any]]] = {
    "branch-completed": (branch_graph(), {"n": 9}),
    "fan-out-join-completed": (fan_join(), {}),
    "for-each-completed": (for_each_graph(), {"items": [1, 2, 3, 4, 5]}),
}


@pytest.fixture
async def harness() -> AsyncIterator[Harness]:
    store = InMemoryExecutionStore()
    async with (
        await WorkflowEnvironment.start_time_skipping(
            data_converter=pydantic_data_converter
        ) as env,
        running_worker(env.client, store, default_registry(MockProvider)) as h,
    ):
        h.env = env
        yield h


async def history_of(harness: Harness, name: str) -> WorkflowHistory:
    definition, trigger_input = SCENARIOS[name]
    request, _ = await harness.run(definition, trigger_input=trigger_input)
    handle = harness.client.get_workflow_handle(
        f"execution-{request.execution_id}", result_type=ExecutionResult
    )
    return await handle.fetch_history()


def commands(history: WorkflowHistory) -> list[tuple[str, str]]:
    """The activities the workflow scheduled, in order: (activity type, node id or '')."""
    scheduled: list[tuple[str, str]] = []
    for event in history.events:
        if not event.HasField("activity_task_scheduled_event_attributes"):
            continue
        attrs = event.activity_task_scheduled_event_attributes
        node_id = ""
        for payload in attrs.input.payloads:
            try:
                body = json.loads(payload.data)
            except ValueError:
                continue
            if isinstance(body, dict) and isinstance(body.get("node"), dict):
                node_id = f"{body.get('step_key') or ''}{body['node']['id']}"
        scheduled.append((attrs.activity_type.name, node_id))
    return scheduled


def replayer() -> Replayer:
    return Replayer(workflows=[ExecutionWorkflow], data_converter=pydantic_data_converter)


@pytest.mark.parametrize("name", sorted(SCENARIOS))
async def test_two_runs_of_the_same_plan_issue_the_same_command_sequence(
    harness: Harness, name: str
) -> None:
    first = commands(await history_of(harness, name))
    second = commands(await history_of(harness, name))

    assert first == second
    assert len(first) > 4


@pytest.mark.parametrize("name", sorted(SCENARIOS))
async def test_a_recorded_history_replays_twice_without_non_determinism(
    harness: Harness, name: str
) -> None:
    history = await history_of(harness, name)

    await replayer().replay_workflow(history)
    await replayer().replay_workflow(history)


async def test_fan_out_siblings_are_started_in_node_id_order(harness: Harness) -> None:
    started = [n for t, n in commands(await history_of(harness, "fan-out-join-completed")) if n]

    assert started == ["start", "a", "b", "c", "j"]


async def test_record_histories(harness: Harness) -> None:
    if not os.environ.get("RECORD_HISTORIES"):
        pytest.skip("set RECORD_HISTORIES=1 to (re)record the committed histories")
    for name in SCENARIOS:
        history = await history_of(harness, name)
        (HISTORIES / f"adr024-{name}.json").write_text(history.to_json())
