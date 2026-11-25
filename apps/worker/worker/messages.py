"""Activity input/output models (one pydantic model per activity: Temporal's pydantic converter)."""

import uuid
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from agentflow_execution import ExecutionRequest, ExecutionStatus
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


class NodeOutcome(_Message):
    output: dict[str, Any]
    branch: str | None = None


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


__all__ = [
    "BeginInput",
    "CloseStepsInput",
    "ExecutionPlan",
    "ExecutionRef",
    "FinishInput",
    "NodeOutcome",
    "NodeRunInput",
    "PlanInput",
    "SkippedInput",
    "StatusOutput",
]
