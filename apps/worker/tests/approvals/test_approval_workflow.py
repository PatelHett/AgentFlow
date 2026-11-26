"""Seam 1 (ADR-014): the workflow pauses for a human decision and resumes on a signal.

Temporal's in-process time-skipping environment, in-memory store. Seam 3 (expiry, cancellation)
lives in ``test_approval_expiry.py`` with the same rig.
"""

import asyncio
import uuid

import pytest
from approval_support import APPROVER, Counting, approval_harness, pending_request  # noqa: F401
from execution_support import Harness, linear, node
from temporalio.client import WorkflowFailureError, WorkflowHandle

from agentflow_execution import (
    STATUS_QUERY_NAME,
    ApprovalStatus,
    ExecutionStatus,
    approval_decided_signal,
    signal_execution,
    workflow_id_for,
)
from worker.store import StepStatus

pytestmark = pytest.mark.anyio


def guarded_workflow() -> dict[str, object]:
    return linear(
        node("ask", "approval.human", {"prompt": "Send the reply to the customer?"}),
        node("send", "action.transform", {"expression": "input.n * 2"}),
    )


async def decide(
    harness: Harness,
    handle: WorkflowHandle,  # type: ignore[type-arg]
    request_id: uuid.UUID,
    status: ApprovalStatus,
) -> None:
    harness.store.decide(request_id, status, APPROVER)
    await signal_execution(harness.client, handle.id, approval_decided_signal(request_id, status))


async def test_the_execution_waits_for_approval_and_an_approval_resumes_it(
    approval_harness: Harness,
) -> None:
    harness = approval_harness
    sent = Counting()
    harness.registry.register("action.transform", sent)
    request = harness.request(guarded_workflow(), trigger_input={"n": 3})
    handle = await harness.start(request)

    request_id = await pending_request(harness.store, request.execution_id)

    store = harness.store
    assert store.statuses[request.execution_id] is ExecutionStatus.WAITING_APPROVAL
    assert await handle.query(STATUS_QUERY_NAME) == "WAITING_APPROVAL"
    assert store.step_statuses(request.execution_id)["ask"] is StepStatus.WAITING_APPROVAL
    assert store.approvals[request_id].requested_action["prompt"] == (
        "Send the reply to the customer?"
    )
    assert sent.calls == 0  # paused: nothing past the gate has run

    await decide(harness, handle, request_id, ApprovalStatus.APPROVED)
    result = await handle.result()

    assert result.status == ExecutionStatus.COMPLETED
    assert result.output == {"send": {"value": 6}}
    assert sent.calls == 1
    assert store.statuses[request.execution_id] is ExecutionStatus.COMPLETED
    assert store.step_statuses(request.execution_id)["ask"] is StepStatus.COMPLETED


async def test_a_rejection_prevents_the_guarded_operation_and_fails_the_execution(
    approval_harness: Harness,
) -> None:
    harness = approval_harness
    sent = Counting()
    harness.registry.register("action.transform", sent)
    request = harness.request(guarded_workflow(), trigger_input={"n": 3})
    handle = await harness.start(request)
    request_id = await pending_request(harness.store, request.execution_id)

    await decide(harness, handle, request_id, ApprovalStatus.REJECTED)
    with pytest.raises(WorkflowFailureError):
        await handle.result()

    store = harness.store
    assert sent.calls == 0
    assert store.statuses[request.execution_id] is ExecutionStatus.FAILED
    assert (store.errors[request.execution_id] or {})["type"] == "ApprovalRejected"
    assert store.step_statuses(request.execution_id)["ask"] is StepStatus.FAILED
    assert "send" not in store.step_statuses(request.execution_id)


async def test_a_signal_for_another_request_does_not_resume_the_execution(
    approval_harness: Harness,
) -> None:
    harness = approval_harness
    request = harness.request(guarded_workflow(), trigger_input={"n": 3})
    handle = await harness.start(request)
    await pending_request(harness.store, request.execution_id)

    await signal_execution(
        harness.client,
        workflow_id_for(request.execution_id),
        approval_decided_signal(uuid.uuid4(), ApprovalStatus.APPROVED),
    )
    await asyncio.sleep(0.3)

    assert harness.store.statuses[request.execution_id] is ExecutionStatus.WAITING_APPROVAL
    assert await handle.query(STATUS_QUERY_NAME) == "WAITING_APPROVAL"
    await handle.terminate("test cleanup")
