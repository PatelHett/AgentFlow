"""ADR-024 seam: Branch, fan-out and Join through the real workflow (time-skipping Temporal)."""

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


class Script:
    """A stand-in `action.transform` handler driven by the node's expression: `echo`, `fail`,
    `sleep:<seconds>`. It records how many ran at the same time."""

    def __init__(self) -> None:
        self.active = 0
        self.max_active = 0
        self.started: list[str] = []

    async def __call__(self, ctx: NodeContext) -> NodeResult:
        command = str(ctx.node.config["expression"])
        self.started.append(ctx.node.id)
        self.active += 1
        self.max_active = max(self.max_active, self.active)
        try:
            if command.startswith("sleep:"):
                await asyncio.sleep(float(command.split(":")[1]))
            elif command == "fail":
                raise NodeExecutionError(ErrorType.TOOL_FAILED, f"{ctx.node.id} failed")
            return NodeResult(output={"value": ctx.node.id})
        finally:
            self.active -= 1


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


def tf(node_id: str, command: str = "1") -> dict[str, Any]:
    return node(node_id, "action.transform", {"expression": command})


def cases(*pairs: tuple[str, str]) -> dict[str, Any]:
    return node(
        "br",
        "condition.branch",
        {"cases": [{"name": n, "expression": e} for n, e in pairs]},
    )


def skip_reason(harness: Harness, request: Any, node_id: str) -> Any:  # noqa: ANN401
    return (harness.store.steps[(request.execution_id, node_id, 1)].details or {}).get(
        "skip_reason"
    )


# --- Branch -----------------------------------------------------------------------------------


async def test_the_first_true_case_is_chosen_and_the_other_paths_are_skipped(
    harness: Harness,
) -> None:
    definition = graph(
        [
            trigger(),
            cases(("big", "input.n > 5"), ("mid", "input.n > 2")),
            tf("a"),
            tf("b"),
            tf("c"),
        ],
        [
            edge("start", "br"),
            edge("br", "a", "big"),
            edge("br", "b", "mid"),
            edge("br", "c", "else"),
        ],
    )

    request, result = await harness.run(definition, trigger_input={"n": 3})

    assert result.status == ExecutionStatus.COMPLETED
    assert set(result.output) == {"b"}
    statuses = harness.store.step_statuses(request.execution_id)
    assert (statuses["a"], statuses["b"], statuses["c"]) == (
        StepStatus.SKIPPED,
        StepStatus.COMPLETED,
        StepStatus.SKIPPED,
    )
    assert skip_reason(harness, request, "a") == "branch_not_taken"
    # ADR-032: the unchosen path is listed under the Branch that did not take it
    branch_id = harness.store.step_ids[(request.execution_id, "br")]
    skipped = harness.store.steps[(request.execution_id, "a", 1)]
    assert (skipped.details or {})["parent_step_id"] == str(branch_id)


async def test_else_runs_when_no_case_matches(harness: Harness) -> None:
    definition = graph(
        [trigger(), cases(("big", "input.n > 5")), tf("a"), tf("c")],
        [edge("start", "br"), edge("br", "a", "big"), edge("br", "c", "else")],
    )

    request, result = await harness.run(definition, trigger_input={"n": 1})

    assert set(result.output) == {"c"}
    assert harness.store.step_statuses(request.execution_id)["a"] is StepStatus.SKIPPED


async def test_a_non_boolean_case_result_fails_the_branch_with_a_typed_error(
    harness: Harness,
) -> None:
    definition = graph(
        [trigger(), cases(("big", "input.n")), tf("a"), tf("c")],
        [edge("start", "br"), edge("br", "a", "big"), edge("br", "c", "else")],
    )
    request = harness.request(definition, trigger_input={"n": 1})
    handle = await harness.start(request)

    with pytest.raises(WorkflowFailureError):
        await handle.result()

    assert harness.store.statuses[request.execution_id] is ExecutionStatus.FAILED
    error = harness.store.errors[request.execution_id] or {}
    assert error["type"] == "BranchResultNotBoolean"
    assert harness.store.step_statuses(request.execution_id)["br"] is StepStatus.FAILED


async def test_an_existing_two_way_branch_runs_unchanged(harness: Harness) -> None:
    definition = graph(
        [
            trigger(),
            node("big", "condition.branch", {"expression": "input.n > 5"}),
            tf("on_true"),
            tf("on_false"),
        ],
        [edge("start", "big"), edge("big", "on_true", "true"), edge("big", "on_false", "false")],
    )

    request, result = await harness.run(definition, trigger_input={"n": 1})

    assert set(result.output) == {"on_false"}
    assert harness.store.step_statuses(request.execution_id)["on_true"] is StepStatus.SKIPPED


# --- fan-out and Join -------------------------------------------------------------------------


def fan_graph(policy: str, *, optional: tuple[str, ...] = (), **commands: str) -> dict[str, Any]:
    a, b = commands.get("a", "1"), commands.get("b", "1")
    edges = [
        edge("start", "a"),
        edge("start", "b"),
        {**edge("a", "j"), "optional": "a" in optional},
        {**edge("b", "j"), "optional": "b" in optional},
    ]
    return graph(
        [trigger(), tf("a", a), tf("b", b), node("j", "control.join", {"policy": policy})], edges
    )


async def test_a_fan_out_runs_its_branches_concurrently(harness: Harness) -> None:
    script = Script()
    harness.registry.register("action.transform", script)

    _, result = await harness.run(fan_graph("all", a="sleep:0.3", b="sleep:0.3"))

    assert result.status == ExecutionStatus.COMPLETED
    assert script.max_active == 2


async def test_join_all_waits_for_every_path_and_keys_its_output_by_node_id(
    harness: Harness,
) -> None:
    harness.registry.register("action.transform", Script())

    request, result = await harness.run(fan_graph("all"))

    assert result.status == ExecutionStatus.COMPLETED
    joined = result.output["j"]
    assert joined["a"] == {"value": "a"}
    assert joined["b"] == {"value": "b"}
    assert joined["status"] == {"completed": ["a", "b"], "skipped": [], "failed": []}
    step = harness.store.steps[(request.execution_id, "j", 1)]
    assert (step.details or {})["join"]["policy"] == "all"


async def test_join_all_with_a_skipped_input_runs_when_one_path_completed(
    harness: Harness,
) -> None:
    definition = graph(
        [
            trigger(),
            cases(("go", "input.go")),
            tf("a"),
            tf("b"),
            tf("c"),
            node("j", "control.join", {"policy": "all"}),
        ],
        [
            edge("start", "a"),
            edge("start", "br"),
            edge("br", "b", "go"),
            edge("br", "c", "else"),
            edge("a", "j"),
            edge("b", "j"),
        ],
    )

    _, result = await harness.run(definition, trigger_input={"go": False})

    joined = result.output["j"]
    assert joined["status"] == {"completed": ["a"], "skipped": ["b"], "failed": []}
    assert joined["b"] is None


async def test_join_all_with_a_failed_path_skips_the_join_and_fails_the_execution(
    harness: Harness,
) -> None:
    harness.registry.register("action.transform", Script())
    request = harness.request(fan_graph("all", b="fail"))
    handle = await harness.start(request)

    with pytest.raises(WorkflowFailureError):
        await handle.result()

    store = harness.store
    assert store.statuses[request.execution_id] is ExecutionStatus.FAILED
    assert (store.errors[request.execution_id] or {})["message"] == "b failed"
    statuses = store.step_statuses(request.execution_id)
    assert statuses["j"] is StepStatus.SKIPPED
    assert skip_reason(harness, request, "j") == "upstream_failed"
    assert statuses["b"] is StepStatus.FAILED


async def test_join_any_runs_on_the_first_completed_path_without_cancelling_the_rest(
    harness: Harness,
) -> None:
    script = Script()
    harness.registry.register("action.transform", script)

    request, result = await harness.run(fan_graph("any", a="sleep:0.05", b="sleep:0.4"))

    assert result.status == ExecutionStatus.COMPLETED
    statuses = harness.store.step_statuses(request.execution_id)
    assert statuses["b"] is StepStatus.COMPLETED  # the slower path still finished
    assert result.output["j"]["status"]["completed"] == ["a"]


async def test_join_any_ignores_a_failed_path_and_fails_only_when_every_path_fails(
    harness: Harness,
) -> None:
    harness.registry.register("action.transform", Script())

    _, result = await harness.run(fan_graph("any", a="fail"))
    assert result.status == ExecutionStatus.COMPLETED

    request = harness.request(fan_graph("any", a="fail", b="fail"))
    handle = await harness.start(request)
    with pytest.raises(WorkflowFailureError):
        await handle.result()
    error = harness.store.errors[request.execution_id] or {}
    assert error["type"] == "JoinFailed"
    assert "a failed" in error["message"]
    assert "b failed" in error["message"]


async def test_join_optional_tolerates_a_failed_optional_path_but_not_a_required_one(
    harness: Harness,
) -> None:
    harness.registry.register("action.transform", Script())

    _, result = await harness.run(fan_graph("optional", optional=("a",), a="fail"))
    assert result.status == ExecutionStatus.COMPLETED
    assert result.output["j"]["status"] == {"completed": ["b"], "skipped": [], "failed": ["a"]}
    assert result.output["j"]["a"] is None

    request = harness.request(fan_graph("optional", optional=("a",), b="fail"))
    handle = await harness.start(request)
    with pytest.raises(WorkflowFailureError):
        await handle.result()
    assert harness.store.statuses[request.execution_id] is ExecutionStatus.FAILED
