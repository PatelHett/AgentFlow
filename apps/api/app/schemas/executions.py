import datetime as dt
import uuid
from typing import Any

from pydantic import BaseModel, Field


class ExecutionCreate(BaseModel):
    workflow_id: uuid.UUID
    version_id: uuid.UUID | None = None  # default: the workflow's latest version
    input: dict[str, Any] = Field(default_factory=dict)


class StepResponse(BaseModel):
    node_id: str
    attempt: int
    status: str
    input: dict[str, Any] | None
    output: dict[str, Any] | None
    error: dict[str, Any] | None
    started_at: dt.datetime | None
    finished_at: dt.datetime | None


class ExecutionResponse(BaseModel):
    id: uuid.UUID
    workflow_id: uuid.UUID
    workflow_version_id: uuid.UUID
    trigger_type: str
    temporal_workflow_id: str
    status: str
    input: dict[str, Any] | None
    output: dict[str, Any] | None
    error: dict[str, Any] | None
    created_at: dt.datetime
    started_at: dt.datetime | None
    finished_at: dt.datetime | None
    steps: list[StepResponse] = Field(default_factory=list)
