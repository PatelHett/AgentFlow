"""Activity input/output models (one pydantic model per activity: Temporal's pydantic converter)."""

import datetime as dt
import uuid
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from agentflow_execution import ExecutionRequest, ExecutionStatus, ScheduledRunRequest
from worker.approvals import ApprovalNeeded
from worker.plan import ExecutionPlan, PlanNode
from worker.store import StepStatus


class _Message(BaseModel):
    model_config = ConfigDict(frozen=True)


class ExecutionRef(_Message):
    organization_id: uuid.UUID
    execution_id: uuid.UUID
    trace_id: str | None = None


class BeginInput(_Message):
    ref: ExecutionRef
    run_id: str


class StatusOutput(_Message):
    status: ExecutionStatus


class PlanInput(_Message):
    request: ExecutionRequest


class NodeRunInput(_Message):
    ref: ExecutionRef
    node: PlanNode
    trigger_input: dict[str, Any]
    upstream: dict[str, dict[str, Any]]
    referenced: dict[str, dict[str, Any]] = Field(default_factory=dict)  # ADR-019: node.reads
    approval_request_id: uuid.UUID | None = None  # set when re-running after an approval (ADR-014)


class NodeOutcome(_Message):
    output: dict[str, Any]
    branch: str | None = None
    approval: ApprovalNeeded | None = None  # the step is paused until a person decides


class FinishInput(_Message):
    ref: ExecutionRef
    status: ExecutionStatus
    output: dict[str, Any] | None = None
    error: dict[str, Any] | None = None


class CloseStepsInput(_Message):
    ref: ExecutionRef
    node_id: str | None
    status: StepStatus
    error: dict[str, Any] | None = None


class SkippedInput(_Message):
    ref: ExecutionRef
    node_ids: list[str] = Field(default_factory=list)


class ReconcileInput(_Message):
    grace_seconds: float = 600.0


class ReconcileResult(_Message):
    reconciled: list[uuid.UUID] = Field(default_factory=list)


class RecordScheduledInput(_Message):
    request: ScheduledRunRequest
    execution_id: uuid.UUID
    scheduled_for: dt.datetime
    now: dt.datetime  # the workflow's (deterministic) clock when the fire started


class RecordedRun(_Message):
    """Outcome of recording a fire. ``run`` is False when the missed-run policy dropped it."""

    execution_id: uuid.UUID
    workflow_version_id: uuid.UUID
    status: ExecutionStatus
    run: bool
    trace_id: str | None = None  # stored on the row by the first attempt; retries read it back


class ScheduledRunResult(_Message):
    execution_id: uuid.UUID
    status: ExecutionStatus
    ran: bool


__all__ = [
    "BeginInput",
    "CloseStepsInput",
    "ExecutionPlan",
    "ExecutionRef",
    "FinishInput",
    "NodeOutcome",
    "NodeRunInput",
    "PlanInput",
    "ReconcileInput",
    "ReconcileResult",
    "RecordScheduledInput",
    "RecordedRun",
    "ScheduledRunResult",
    "SkippedInput",
    "StatusOutput",
]
