"""Seam 3 (ADR-014): expiry and cancellation while an execution waits for a person.

Temporal time-skipping: the expiry timer fires without waiting a day.
"""

import pytest
from approval_support import (
    Counting,
    approval_harness,
    pending_request,
    skip_past_expiry,
)  # noqa: F401
from execution_support import Harness, linear, node
from temporalio.client import WorkflowFailureError

from agentflow_execution import ApprovalStatus, ExecutionStatus
from worker.store import StepStatus

pytestmark = pytest.mark.anyio


def guarded_workflow() -> dict[str, object]:
    return linear(
        node("ask", "approval.human", {"prompt": "Delete the archive?"}),
        node("delete", "action.transform", {"expression": "input.n * 2"}),
    )


async def test_an_unanswered_request_expires_and_the_guarded_operation_never_runs(
    approval_harness: Harness,
) -> None:
    harness = approval_harness
    deleted = Counting()
    harness.registry.register("action.transform", deleted)
    request = harness.request(guarded_workflow(), trigger_input={"n": 3})
    handle = await harness.start(request)
    request_id = await pending_request(harness.store, request.execution_id)

    await skip_past_expiry(harness)  # the expiry timer fires
    with pytest.raises(WorkflowFailureError):
        await handle.result()

    store = harness.store
    assert deleted.calls == 0
    assert store.approvals[request_id].status is ApprovalStatus.EXPIRED
    assert store.statuses[request.execution_id] is ExecutionStatus.FAILED
    assert (store.errors[request.execution_id] or {})["type"] == "ApprovalExpired"
    assert store.step_statuses(request.execution_id)["ask"] is StepStatus.FAILED


async def test_a_decision_that_loses_the_race_with_expiry_is_ignored(
    approval_harness: Harness,
) -> None:
    harness = approval_harness
    request = harness.request(guarded_workflow(), trigger_input={"n": 3})
    handle = await harness.start(request)
    request_id = await pending_request(harness.store, request.execution_id)

    await skip_past_expiry(harness)
    with pytest.raises(WorkflowFailureError):
        await handle.result()
    harness.store.decide(request_id, ApprovalStatus.APPROVED, request.organization_id)  # too late

    assert harness.store.approvals[request_id].status is ApprovalStatus.EXPIRED
    assert harness.store.statuses[request.execution_id] is ExecutionStatus.FAILED


async def test_cancelling_while_waiting_ends_the_execution_and_closes_the_request(
    approval_harness: Harness,
) -> None:
    harness = approval_harness
    deleted = Counting()
    harness.registry.register("action.transform", deleted)
    request = harness.request(guarded_workflow(), trigger_input={"n": 3})
    handle = await harness.start(request)
    request_id = await pending_request(harness.store, request.execution_id)

    await handle.cancel()
    with pytest.raises(WorkflowFailureError):
        await handle.result()

    store = harness.store
    assert deleted.calls == 0
    assert store.statuses[request.execution_id] is ExecutionStatus.CANCELLED
    assert store.step_statuses(request.execution_id)["ask"] is StepStatus.CANCELLED
    assert store.approvals[request_id].status is ApprovalStatus.EXPIRED  # nobody can decide it now
