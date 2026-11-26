"""Seam 1 (ADR-014 x ADR-012): a Tool flagged as requiring approval runs only after a person
approves exactly that call. The approval is a grant bound to the execution, the tool and the
arguments, and it is single use.
"""

import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass

import pytest
from approval_support import APPROVER, pending_request
from execution_support import ORG, Harness, InMemoryExecutionStore, linear, node, running_worker
from pydantic import BaseModel
from temporalio.client import WorkflowFailureError
from temporalio.contrib.pydantic import pydantic_data_converter
from temporalio.testing import WorkflowEnvironment

from agentflow_execution import (
    ApprovalStatus,
    ExecutionStatus,
    approval_decided_signal,
    signal_execution,
)
from agentflow_llm import MockProvider
from agentflow_tools import (
    ApprovalGrant,
    InMemoryAuditSink,
    InMemoryToolPermissions,
    ToolRegistry,
    ToolRunner,
    arguments_digest,
)
from agentflow_tools.testing import MockTool, mock_tool
from worker.registry import default_registry
from worker.store import StepStatus

pytestmark = pytest.mark.anyio


class SendIn(BaseModel):
    to: str
    body: str


class SendOut(BaseModel):
    sent: bool


class StoreBackedVerifier:
    """Stands in for the Postgres verifier: accepts a grant only for an approved request of this
    execution, tool and arguments, once."""

    def __init__(self, store: InMemoryExecutionStore) -> None:
        self.store = store
        self.used: set[str] = set()

    async def verify(
        self,
        organization_id: uuid.UUID,
        grant: ApprovalGrant,
        tool: str,
        arguments_digest: str,
        execution_id: uuid.UUID | None,
    ) -> bool:
        request = self.store.approvals.get(uuid.UUID(grant.token))
        if (
            request is None
            or request.status is not ApprovalStatus.APPROVED
            or request.tool_name != tool
            or request.arguments_digest != arguments_digest
            or request.execution_id != execution_id
            or grant.token in self.used
        ):
            return False
        self.used.add(grant.token)
        return True


@dataclass
class Rig:
    harness: Harness
    send: MockTool
    audit: InMemoryAuditSink


@pytest.fixture
async def rig() -> AsyncIterator[Rig]:
    send = mock_tool(
        "mail.send", SendIn, SendOut, result=SendOut(sent=True), requires_approval=True
    )
    registry = ToolRegistry()
    registry.register(send.spec)
    registry.seal()
    audit = InMemoryAuditSink()
    store = InMemoryExecutionStore()
    runner = ToolRunner(
        registry,
        InMemoryToolPermissions({ORG: {"mail.send"}}),
        audit,
        approvals=StoreBackedVerifier(store),
    )
    provider = MockProvider()
    async with (
        await WorkflowEnvironment.start_time_skipping(
            data_converter=pydantic_data_converter
        ) as env,
        running_worker(
            env.client, store, default_registry(lambda: provider, tools=runner), tools=runner
        ) as harness,
    ):
        yield Rig(harness, send, audit)


def send_workflow(body: str = "hello") -> dict[str, object]:
    return linear(
        node(
            "send", "action.tool", {"tool": "mail.send", "arguments": {"to": "a@b.c", "body": body}}
        )
    )


async def test_a_sensitive_tool_pauses_for_approval_then_runs_exactly_once(rig: Rig) -> None:
    harness = rig.harness
    request = harness.request(send_workflow("hello"))
    handle = await harness.start(request)
    request_id = await pending_request(harness.store, request.execution_id)

    pending = harness.store.approvals[request_id]
    assert pending.requested_action["kind"] == "tool_call"
    assert pending.tool_name == "mail.send"
    assert pending.arguments_digest is not None
    assert rig.send.calls == []  # nothing was sent while waiting
    assert harness.store.statuses[request.execution_id] is ExecutionStatus.WAITING_APPROVAL

    harness.store.decide(request_id, ApprovalStatus.APPROVED, APPROVER)
    await signal_execution(
        harness.client, handle.id, approval_decided_signal(request_id, ApprovalStatus.APPROVED)
    )
    result = await handle.result()

    assert result.status == ExecutionStatus.COMPLETED
    assert result.output == {"send": {"sent": True}}
    assert len(rig.send.calls) == 1
    assert harness.store.step_statuses(request.execution_id)["send"] is StepStatus.COMPLETED


async def test_a_rejected_sensitive_tool_call_never_runs(rig: Rig) -> None:
    harness = rig.harness
    request = harness.request(send_workflow())
    handle = await harness.start(request)
    request_id = await pending_request(harness.store, request.execution_id)

    harness.store.decide(request_id, ApprovalStatus.REJECTED, APPROVER)
    await signal_execution(
        harness.client, handle.id, approval_decided_signal(request_id, ApprovalStatus.REJECTED)
    )
    with pytest.raises(WorkflowFailureError):
        await handle.result()

    assert rig.send.calls == []
    assert (harness.store.errors[request.execution_id] or {})["type"] == "ApprovalRejected"
    assert all(e.outcome != "succeeded" for e in rig.audit.entries)


async def test_the_approver_is_shown_the_complete_long_arguments_with_digest_and_size(
    rig: Rig,
) -> None:
    harness = rig.harness
    body = "line of the message\n" * 1000  # 20 000 characters: far more than a preview
    request = harness.request(send_workflow(body))
    await harness.start(request)
    request_id = await pending_request(harness.store, request.execution_id)

    pending = harness.store.approvals[request_id]
    shown = pending.requested_action["arguments"]
    assert shown == {"to": "a@b.c", "body": body}  # complete, never a prefix
    assert pending.arguments_digest == arguments_digest("mail.send", {"to": "a@b.c", "body": body})


async def test_arguments_above_the_cap_are_refused_before_any_approval_is_requested(
    rig: Rig,
) -> None:
    harness = rig.harness
    request = harness.request(send_workflow("x" * 200_000))

    with pytest.raises(WorkflowFailureError):
        await (await harness.start(request)).result()

    assert harness.store.approvals == {}  # fail closed: nobody is asked to approve what they
    assert rig.send.calls == []  # cannot be shown in full
    error = harness.store.errors[request.execution_id] or {}
    assert error["type"] == "ToolDenied"
    assert "too large to be approved" in error["message"]
