"""Names and message shapes shared by the API and the worker. Pure data: no I/O, no Temporal."""

import json
import re
import uuid
from enum import StrEnum
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

WORKFLOW_NAME = "ExecutionWorkflow"
DEFAULT_TASK_QUEUE = "agentflow-executions"
SIGNAL_NAME = "deliver_signal"
STATUS_QUERY_NAME = "execution_state"
APPROVAL_SIGNAL = "approval.decided"  # ADR-014: a person decided an approval request


class ExecutionStatus(StrEnum):
    """Mirrors the database CHECK constraint on workflow_executions.status (ADR-003)."""

    PENDING = "PENDING"
    RUNNING = "RUNNING"
    WAITING_APPROVAL = "WAITING_APPROVAL"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"


class ApprovalStatus(StrEnum):
    """Mirrors the database CHECK constraint on approval_requests.status (ADR-003, ADR-014)."""

    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"
    EXPIRED = "expired"


TERMINAL_STATUSES = frozenset(
    {ExecutionStatus.COMPLETED, ExecutionStatus.FAILED, ExecutionStatus.CANCELLED}
)


class ErrorType(StrEnum):
    """Machine-readable failure kinds stored in the execution and step ``error`` columns."""

    WORKFLOW_INVALID = "WorkflowInvalid"
    UNSUPPORTED_NODE_TYPE = "UnsupportedNodeType"
    EXPRESSION_ERROR = "ExpressionError"
    AGENT_FAILED = "AgentFailed"
    TOOL_FAILED = "ToolFailed"
    TOOL_DENIED = "ToolDenied"
    ACTIVITY_FAILED = "ActivityFailed"
    ACTIVITY_TIMEOUT = "ActivityTimeout"
    EXECUTION_TIMEOUT = "ExecutionTimeout"
    EXECUTION_NOT_FOUND = "ExecutionNotFound"
    ATTEMPT_ABANDONED = "AttemptAbandoned"
    EXECUTION_CANCELLED = "ExecutionCancelled"
    DISPATCH_FAILED = "DispatchFailed"
    WORKFLOW_ARCHIVED = "WorkflowArchived"  # ADR-015: a scheduled run of an archived workflow
    MISSED_SCHEDULE = "MissedSchedule"  # ADR-015: a late scheduled run that was dropped
    QUOTA_EXCEEDED = "QuotaExceeded"  # ADR-015/017: a scheduled fire the plan had no room for
    DST_SKIPPED = "DstSkipped"  # ADR-015: a local time that does not exist (spring forward)
    APPROVAL_REJECTED = "ApprovalRejected"  # ADR-014: a person rejected the guarded operation
    APPROVAL_EXPIRED = "ApprovalExpired"  # ADR-014: nobody decided in time
    EXECUTION_TERMINATED = "ExecutionTerminated"  # reconciled: Temporal terminated the workflow
    WORKFLOW_MISSING = "WorkflowMissing"  # reconciled: the row is open but Temporal has no workflow
    WORKFLOW_CLOSED = "WorkflowClosed"  # reconciled: the workflow closed without recording a result
    PAYLOAD_TOO_LARGE = "PayloadTooLarge"  # ADR-011: a node output or activity input over the cap
    # ADR-019: References and agent.run
    REFERENCE_UNRESOLVED = "ReferenceUnresolved"  # a path is missing or null at run time
    REFERENCE_TYPE_ERROR = "ReferenceTypeError"  # the resolved value does not match its port type
    REFERENCE_VALUE_TOO_LARGE = "ReferenceValueTooLarge"  # a resolved value over 256 KiB
    AGENT_VERSION_UNAVAILABLE = "AgentVersionUnavailable"  # the Agent Version is archived/removed
    # ADR-024: control flow
    BRANCH_RESULT_NOT_BOOLEAN = "BranchResultNotBoolean"
    FOR_EACH_TOO_MANY_ITEMS = "ForEachTooManyItems"
    FOR_EACH_INVALID_ITEMS = "ForEachInvalidItems"
    JOIN_FAILED = "JoinFailed"
    EXECUTION_TOO_LARGE = "ExecutionTooLarge"
    ITEM_TOO_LARGE = "ItemTooLarge"


# Largest JSON payload (a node output, or all the upstream outputs of one node) that travels
# through Temporal. Temporal warns at 512 KiB and fails the workflow task at 2 MiB, which would
# hang the run; staying under the warning limit turns it into a clean typed failure instead.
MAX_PAYLOAD_BYTES = 500_000


def payload_size(value: object) -> int:
    """Size in bytes of ``value`` as it would be serialised into a Temporal payload."""
    return len(json.dumps(value, ensure_ascii=False, default=str).encode())


_TRACE_ID = re.compile(r"[0-9a-f]{32}")


def new_trace_id() -> str:
    """A W3C-style trace id: 32 lowercase hex characters."""
    return uuid.uuid4().hex


def valid_trace_id(value: str | None) -> bool:
    return value is not None and _TRACE_ID.fullmatch(value) is not None and set(value) != {"0"}


def workflow_id_for(execution_id: uuid.UUID) -> str:
    """The stable Temporal workflow id of an execution: one execution, one workflow id."""
    return f"execution-{execution_id}"


class _Message(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class ExecutionRequest(_Message):
    """Everything the workflow needs to start. The graph itself is loaded by an activity."""

    organization_id: uuid.UUID
    execution_id: uuid.UUID
    workflow_id: uuid.UUID
    workflow_version_id: uuid.UUID
    trigger_type: str = "manual"
    trigger_input: dict[str, Any] = Field(default_factory=dict)
    timeout_seconds: int | None = Field(default=None, gt=0)  # whole-execution budget
    trace_id: str | None = None  # correlates API request, workflow, activities, LLM calls
    # ADR-024: what a failed parallel path does to its running siblings: cancel them at once
    # (default) or let them finish for up to 30 s first
    on_failure: Literal["fail_fast", "finish_siblings"] = "fail_fast"


class ExecutionResult(_Message):
    status: ExecutionStatus
    output: dict[str, Any] | None = None
    error: dict[str, Any] | None = None
    signals_received: list[str] = Field(default_factory=list)


class SignalMessage(_Message):
    """A generic signal; ``signal_id`` makes redelivery harmless (ADR-014 builds on it)."""

    signal_id: str = Field(min_length=1)
    name: str = Field(min_length=1)
    payload: dict[str, Any] = Field(default_factory=dict)


def approval_decided_signal(request_id: uuid.UUID, status: ApprovalStatus) -> SignalMessage:
    """The signal the API sends when a person decides. It only wakes the workflow: the decision
    itself is read back from the database, so a forged or stale signal changes nothing."""
    return SignalMessage(
        signal_id=f"approval-{request_id}-{status.value}",
        name=APPROVAL_SIGNAL,
        payload={"request_id": str(request_id), "status": status.value},
    )


class WorkflowOutcome(StrEnum):
    """What Temporal says about the workflow of an execution (see ``workflow_outcome``)."""

    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"
    TERMINATED = "terminated"
    TIMED_OUT = "timed_out"
    MISSING = "missing"  # Temporal has no workflow with that id (never started, or retention)


def reconciled_terminal(outcome: WorkflowOutcome) -> tuple[ExecutionStatus, dict[str, Any]] | None:
    """The terminal state an execution row must take when its workflow is no longer running but
    the row is still open, with the recorded reason. None while the workflow still runs."""
    if outcome is WorkflowOutcome.RUNNING:
        return None
    if outcome is WorkflowOutcome.CANCELLED:
        return ExecutionStatus.CANCELLED, _reconciled(
            ErrorType.EXECUTION_CANCELLED, "the workflow was cancelled and closed without a result"
        )
    reasons = {
        WorkflowOutcome.TERMINATED: (
            ErrorType.EXECUTION_TERMINATED,
            "the workflow was terminated before it could record a result",
        ),
        WorkflowOutcome.TIMED_OUT: (
            ErrorType.EXECUTION_TIMEOUT,
            "the workflow timed out in Temporal before it could record a result",
        ),
        WorkflowOutcome.MISSING: (
            ErrorType.WORKFLOW_MISSING,
            "the execution engine has no workflow for this execution",
        ),
        WorkflowOutcome.FAILED: (
            ErrorType.WORKFLOW_CLOSED,
            "the workflow failed without recording a result",
        ),
        WorkflowOutcome.COMPLETED: (
            ErrorType.WORKFLOW_CLOSED,
            "the workflow completed without recording its result",
        ),
    }
    error_type, message = reasons[outcome]
    return ExecutionStatus.FAILED, _reconciled(error_type, message)


def _reconciled(error_type: ErrorType, message: str) -> dict[str, Any]:
    return {"type": error_type.value, "message": message, "reconciled": True}
