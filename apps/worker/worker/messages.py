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


class ItemRef(_Message):
    """Where a For-Each element lives (ADR-024): the For-Each Step's key and the element index.
    The element itself is read from the store by the activity, never carried in history."""

    step_key: str
    index: int


class IterationInfo(_Message):
    """A body Step's place in its For-Each (ADR-024), recorded in the Step's ``details``."""

    index: int
    total: int
    parent_step_id: uuid.UUID | None = None
    for_each_id: str
    is_entry: bool = False  # the body entry receives the element as its upstream data


class JoinStatus(_Message):
    """The outcome of the paths into a Join (ADR-024)."""

    policy: str
    completed: list[str] = Field(default_factory=list)
    skipped: list[str] = Field(default_factory=list)
    failed: list[str] = Field(default_factory=list)
    errors: dict[str, str] = Field(default_factory=dict)  # failed path -> error message
    fail: bool = False  # every path of an `any` Join failed: the Join Step fails (JoinFailed)


class NodeRunInput(_Message):
    ref: ExecutionRef
    node: PlanNode
    trigger_input: dict[str, Any]
    upstream: dict[str, dict[str, Any]]
    referenced: dict[str, dict[str, Any]] = Field(default_factory=dict)  # ADR-019: node.reads
    approval_request_id: uuid.UUID | None = None  # set when re-running after an approval (ADR-014)
    # ADR-024
    step_key: str | None = None  # the Step's node_id; a body Step is `<for_each>[<i>]/<node>`
    item_ref: ItemRef | None = None
    iteration: IterationInfo | None = None
    join: JoinStatus | None = None


class ForEachStartInput(_Message):
    ref: ExecutionRef
    node: PlanNode
    step_key: str
    trigger_input: dict[str, Any]
    upstream: dict[str, dict[str, Any]]
    referenced: dict[str, dict[str, Any]] = Field(default_factory=dict)
    item_ref: ItemRef | None = None  # the enclosing For-Each element, for a nested For-Each
    iteration: IterationInfo | None = None


class ForEachStarted(_Message):
    count: int
    step_id: uuid.UUID | None = None
    attempt: int = 1


class ForEachFinishInput(_Message):
    ref: ExecutionRef
    step_key: str
    attempt: int
    results: list[Any] | None = None
    count: int = 0
    failed: int = 0
    error: dict[str, Any] | None = None
    iteration: IterationInfo | None = None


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
    reasons: dict[str, str] = Field(default_factory=dict)  # ADR-024: node id -> skip reason
    iteration: IterationInfo | None = None  # the body Steps of one iteration
    parents: dict[str, str] = Field(default_factory=dict)  # skipped node -> its Branch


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
    "ForEachFinishInput",
    "ForEachStartInput",
    "ForEachStarted",
    "ItemRef",
    "IterationInfo",
    "JoinStatus",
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
