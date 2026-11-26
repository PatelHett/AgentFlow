"""Shared rig for the ADR-014 workflow tests: time-skipping Temporal, in-memory store."""

import asyncio
import uuid
from datetime import timedelta
from collections.abc import AsyncIterator

import pytest
from execution_support import Harness, InMemoryExecutionStore, running_worker
from temporalio.contrib.pydantic import pydantic_data_converter
from temporalio.testing import WorkflowEnvironment

from agentflow_execution import ApprovalStatus
from agentflow_llm import MockProvider
from worker.registry import NodeContext, NodeResult, default_registry

APPROVER = uuid.UUID("00000000-0000-0000-0000-0000000000b1")


@pytest.fixture
async def approval_harness() -> AsyncIterator[Harness]:
    store = InMemoryExecutionStore()
    provider = MockProvider()
    async with (
        await WorkflowEnvironment.start_time_skipping(
            data_converter=pydantic_data_converter
        ) as env,
        running_worker(
            env.client, store, default_registry(lambda: provider), approval_ttl_seconds=900
        ) as harness,
    ):
        harness.env = env
        yield harness


class Counting:
    """A downstream node handler that records that the guarded operation ran."""

    def __init__(self) -> None:
        self.calls = 0

    async def __call__(self, ctx: NodeContext) -> NodeResult:
        self.calls += 1
        return NodeResult(output={"value": ctx.trigger_input.get("n", 0) * 2})


async def pending_request(store: InMemoryExecutionStore, execution_id: uuid.UUID) -> uuid.UUID:
    """Wait (real time) until the workflow has created the approval request."""
    for _ in range(300):
        for request in store.approvals.values():
            if request.execution_id == execution_id and request.status is ApprovalStatus.PENDING:
                return request.id
        await asyncio.sleep(0.02)
    raise AssertionError("no approval request was created")


async def skip_past_expiry(harness: Harness) -> None:
    """Advance Temporal's clock beyond the approval's expiry (the test rig's TTL is 900 s)."""
    await harness.env.sleep(timedelta(seconds=1000))
