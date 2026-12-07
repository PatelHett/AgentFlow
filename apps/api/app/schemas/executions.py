import datetime as dt
import uuid
from typing import Any

from pydantic import AliasChoices, BaseModel, Field


class ExecutionCreate(BaseModel):
    workflow_id: uuid.UUID
    # Default: the workflow's latest version. ``workflow_version_id`` (the name an execution
    # reports) is accepted too, so "Run again" can send a past run's own fields back.
    version_id: uuid.UUID | None = Field(
        default=None, validation_alias=AliasChoices("version_id", "workflow_version_id")
    )
    input: dict[str, Any] = Field(default_factory=dict)


class UsageSummary(BaseModel):
    """Token usage and estimated model cost (a step's, or the sum over an execution)."""

    llm_calls: int
    prompt_tokens: int
    completion_tokens: int
    total_tokens: int
    estimated_cost_usd: str | None  # decimal string; None when no price is known at all
    cost_complete: bool  # False when some call used a model with an unknown price


class ToolCallRecord(BaseModel):
    """One Tool call made inside a Step (ADR-032). ``would_have_called`` marks a call that was
    recorded but not executed (Playground, ADR-020): it has no result and is never shown as one."""

    name: str
    arguments: Any = None
    result: Any = None
    error: Any = None
    duration_ms: int | None = None
    would_have_called: bool = False
    approval_state: str | None = None  # a Sensitive call that is waiting, read-only


class JoinInput(BaseModel):
    node_id: str
    status: str


class JoinSummary(BaseModel):
    policy: str
    inputs: list[JoinInput] = Field(default_factory=list)


class ForEachSummary(BaseModel):
    count: int
    failed: int = 0


class StepSummary(BaseModel):
    """A Step without its payloads: what the Timeline needs (ADR-032)."""

    id: uuid.UUID
    node_id: str
    attempt: int  # attempts of one node are separate rows: that is the retry history
    status: str
    error: dict[str, Any] | None
    failure_reason: str | None
    started_at: dt.datetime | None
    finished_at: dt.datetime | None
    duration_ms: int | None
    usage: UsageSummary | None
    llm_correlation_ids: list[str] = Field(default_factory=list)
    trace_id: str | None
    input_bytes: int | None = None  # UTF-8 size of the (redacted) payload; None when absent
    output_bytes: int | None = None
    model: str | None = None
    skip_reason: str | None = None
    parent_step_id: uuid.UUID | None = None  # ADR-024 nesting
    iteration_index: int | None = None
    iteration_total: int | None = None
    branch: str | None = None  # ADR-024: the path a Branch chose
    join: JoinSummary | None = None  # ADR-024: a Join's policy and the outcome of its paths
    for_each: ForEachSummary | None = None  # ADR-024: item count and failures of a For-Each
    tool_call_count: int = 0
    would_have_called: bool = False  # some Tool call was recorded but not executed


class StepResponse(StepSummary):
    """The detail form. A payload larger than 64 KiB is not inlined: its ``*_preview`` holds the
    first 64 KiB of its JSON text and the full content comes from ``.../payload``."""

    input: dict[str, Any] | None = None
    output: dict[str, Any] | None = None
    input_preview: str | None = None
    output_preview: str | None = None
    tool_calls: list[ToolCallRecord] = Field(default_factory=list)
    agent_version_id: str | None = None
    settings_snapshot: dict[str, Any] | None = None
    # ADR-027: outcome, verified flag and every Agent attempt / Evaluator call of this Step
    evaluation: dict[str, Any] | None = None


class PayloadResponse(BaseModel):
    part: str
    bytes: int
    data: dict[str, Any] | None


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
    steps: list[StepSummary] = Field(default_factory=list)
    steps_total: int | None = None  # Steps recorded (``steps`` holds at most 1,000)
    last_event_seq: int | None = None  # events up to here are reflected in ``steps``
    playground: bool = False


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
