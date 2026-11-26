"""Reconciliation: open execution rows whose Temporal workflow is closed or missing are closed.

Uses a real (time-skipping) Temporal server and really terminates a workflow: no code of the
workflow runs on termination, which is exactly how a row is left RUNNING forever.
"""

import asyncio
import datetime as dt
from collections.abc import AsyncIterator
from datetime import timedelta

import pytest
from execution_support import Harness, InMemoryExecutionStore, linear, node, running_worker
from temporalio.contrib.pydantic import pydantic_data_converter
from temporalio.testing import WorkflowEnvironment

from agentflow_execution import ExecutionStatus, workflow_id_for
from agentflow_llm import MockProvider
from worker.reconcile import reconcile_open_executions
from worker.registry import NodeContext, NodeResult, default_registry
from worker.store import StepStatus

pytestmark = pytest.mark.anyio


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


async def hang(ctx: NodeContext) -> NodeResult:
    await asyncio.sleep(3600)
    return NodeResult(output={})


async def wait_for_step(harness: Harness, execution_id: object) -> None:
    for _ in range(100):
        if any(key[0] == execution_id for key in harness.store.steps):
            return
        await asyncio.sleep(0.05)
    raise AssertionError("the node never started")


async def test_a_terminated_workflow_leaves_a_running_row_until_reconciled(
    harness: Harness,
) -> None:
    harness.registry.register("action.transform", hang)
    request = harness.request(linear(node("slow", "action.transform", {"expression": "1"})))
    handle = await harness.start(request)
    await wait_for_step(harness, request.execution_id)
    await handle.terminate("operator terminated it")
    store = harness.store
    assert store.statuses[request.execution_id] is ExecutionStatus.RUNNING  # the bug: stuck

    done = await reconcile_open_executions(store, harness.client, grace=timedelta(0))

    assert [(r.execution_id, r.status) for r in done] == [
        (request.execution_id, ExecutionStatus.FAILED)
    ]
    assert store.statuses[request.execution_id] is ExecutionStatus.FAILED
    error = store.errors[request.execution_id] or {}
    assert error["type"] == "ExecutionTerminated"
    assert error["reconciled"] is True
    assert store.step_statuses(request.execution_id)["slow"] is StepStatus.FAILED


async def test_a_workflow_that_is_still_running_is_left_alone(harness: Harness) -> None:
    harness.registry.register("action.transform", hang)
    request = harness.request(linear(node("slow", "action.transform", {"expression": "1"})))
    handle = await harness.start(request)
    await wait_for_step(harness, request.execution_id)

    done = await reconcile_open_executions(harness.store, harness.client, grace=timedelta(0))

    assert done == []
    assert harness.store.statuses[request.execution_id] is ExecutionStatus.RUNNING
    await handle.terminate("cleanup")


async def test_an_open_row_with_no_workflow_is_failed_after_the_grace_period(
    harness: Harness,
) -> None:
    request = harness.request(linear(node("n", "action.transform", {"expression": "1"})))
    assert workflow_id_for(request.execution_id)  # never started: no workflow exists
    store = harness.store

    assert await reconcile_open_executions(store, harness.client, grace=timedelta(hours=1)) == []
    assert store.statuses[request.execution_id] is ExecutionStatus.PENDING

    store.created[request.execution_id] = dt.datetime.now(dt.UTC) - timedelta(hours=2)
    done = await reconcile_open_executions(store, harness.client, grace=timedelta(hours=1))

    assert [r.status for r in done] == [ExecutionStatus.FAILED]
    assert (store.errors[request.execution_id] or {})["type"] == "WorkflowMissing"
    # reconciling again is a no-op: the row is terminal
    assert await reconcile_open_executions(store, harness.client, grace=timedelta(0)) == []
