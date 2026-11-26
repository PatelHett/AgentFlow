"""Determinism: recorded workflow histories must replay against the current workflow code.

Histories in ``histories/`` were recorded from real runs (time-skipping Temporal) with released
code: ``adr011-*`` with the first release (e376c53), ``adr014-*`` after approvals were added, and
``patched-v1-*`` with the patched guards of this branch. Replaying them is what a redeploy does to
every in-flight execution; a non-determinism error here means a change needs a
``workflow.patched`` guard (see docs/architecture/execution.md, "Workflow versioning").
When a release adds a patch, record new histories with it and keep the old files.
"""

import pathlib
from datetime import timedelta

import pytest
from execution_support import InMemoryExecutionStore, linear, node, running_worker
from temporalio import workflow
from temporalio.client import WorkflowHistory
from temporalio.contrib.pydantic import pydantic_data_converter
from temporalio.testing import WorkflowEnvironment
from temporalio.worker import Replayer, WorkflowReplayResult

from agentflow_execution import WORKFLOW_NAME, ExecutionRequest, ExecutionResult
from agentflow_llm import MockProvider
from worker.registry import default_registry
from worker.workflows.execution import ExecutionWorkflow

pytestmark = pytest.mark.anyio

HISTORIES = pathlib.Path(__file__).parent / "histories"
RECORDED = sorted(HISTORIES.glob("*.json"))


def replayer(*workflows: type) -> Replayer:
    return Replayer(workflows=workflows, data_converter=pydantic_data_converter)


def load(path: pathlib.Path) -> WorkflowHistory:
    return WorkflowHistory.from_json(path.stem, path.read_text())


def test_there_are_recorded_histories_for_every_release() -> None:
    names = {p.name.split("-")[0] for p in RECORDED}
    assert {"adr011", "adr014", "patched"} <= names


@pytest.mark.parametrize("path", RECORDED, ids=lambda p: p.stem)
async def test_every_recorded_history_replays_on_the_current_workflow(
    path: pathlib.Path,
) -> None:
    await replayer(ExecutionWorkflow).replay_workflow(load(path))


async def test_a_history_recorded_by_the_current_code_replays() -> None:
    store = InMemoryExecutionStore()
    async with (
        await WorkflowEnvironment.start_time_skipping(
            data_converter=pydantic_data_converter
        ) as env,
        running_worker(env.client, store, default_registry(MockProvider)) as harness,
    ):
        request, result = await harness.run(
            linear(node("t", "action.transform", {"expression": "input.n * 2"})),
            trigger_input={"n": 4},
        )
        assert result.output == {"t": {"value": 8}}
        handle = env.client.get_workflow_handle(
            f"execution-{request.execution_id}", result_type=ExecutionResult
        )
        history = await handle.fetch_history()

    await replayer(ExecutionWorkflow).replay_workflow(history)


@workflow.defn(name=WORKFLOW_NAME, sandboxed=False)
class UnguardedChange:
    """What an unguarded edit looks like: one extra timer before the first activity."""

    @workflow.run
    async def run(self, request: ExecutionRequest) -> ExecutionResult:
        await workflow.sleep(timedelta(seconds=1))
        raise AssertionError("unreachable on replay")


async def test_an_unguarded_change_is_detected_by_replay() -> None:
    path = HISTORIES / "patched-v1-branching-completed.json"

    result: WorkflowReplayResult = await replayer(UnguardedChange).replay_workflow(
        load(path), raise_on_replay_failure=False
    )

    assert result.replay_failure is not None
