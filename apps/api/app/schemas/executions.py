import datetime as dt
import uuid
from typing import Any

from pydantic import BaseModel, Field


class ExecutionCreate(BaseModel):
    workflow_id: uuid.UUID
    version_id: uuid.UUID | None = None  # default: the workflow's latest version
    input: dict[str, Any] = Field(default_factory=dict)


class UsageSummary(BaseModel):
    """Token usage and estimated model cost (a step's, or the sum over an execution)."""

    llm_calls: int
    prompt_tokens: int
    completion_tokens: int
    total_tokens: int
    estimated_cost_usd: str | None  # decimal string; None when no price is known at all
    cost_complete: bool  # False when some call used a model with an unknown price


class StepResponse(BaseModel):
    id: uuid.UUID
    node_id: str
    attempt: int  # attempts of one node are separate rows: that is the retry history
    status: str
    input: dict[str, Any] | None
    output: dict[str, Any] | None
    error: dict[str, Any] | None
    failure_reason: str | None
    started_at: dt.datetime | None
    finished_at: dt.datetime | None
    duration_ms: int | None
    usage: UsageSummary | None
    llm_correlation_ids: list[str] = Field(default_factory=list)
    trace_id: str | None


class ExecutionResponse(BaseModel):
    id: uuid.UUID
    workflow_id: uuid.UUID | None  # None only for a Playground run (ADR-020)
    workflow_version_id: uuid.UUID | None
    agent_id: uuid.UUID | None = None  # set only for a Playground run
    trigger_type: str
    temporal_workflow_id: str
    status: str
    input: dict[str, Any] | None
    output: dict[str, Any] | None
    error: dict[str, Any] | None
    failure_reason: str | None
    trace_id: str | None
    created_at: dt.datetime
    started_at: dt.datetime | None
    finished_at: dt.datetime | None
    duration_ms: int | None
    usage: UsageSummary | None
    schedule_id: uuid.UUID | None = None
    scheduled_for: dt.datetime | None = None
    webhook_id: uuid.UUID | None = None  # ADR-028: the webhook that started this run
    steps: list[StepResponse] = Field(default_factory=list)


class ExecutionPage(BaseModel):
    items: list[ExecutionResponse]
    next_cursor: str | None


class StepPage(BaseModel):
    items: list[StepResponse]
    next_cursor: str | None


class EventResponse(BaseModel):
    """One structured log record or status change, correlated with its execution and step."""

    id: uuid.UUID
    seq: int
    execution_id: uuid.UUID
    node_id: str | None
    attempt: int | None
    kind: str
    level: str
    message: str
    status: str | None  # the new status, for ``*.status`` events
    data: dict[str, Any] | None
    trace_id: str | None
    created_at: dt.datetime


class EventPage(BaseModel):
    items: list[EventResponse]
    next_cursor: str | None


class StreamToken(BaseModel):
    token: str
    expires_at: dt.datetime
