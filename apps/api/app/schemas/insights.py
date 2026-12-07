"""Usage dashboard responses. Metadata and aggregates only: never an input, output or payload."""

import datetime as dt
import uuid
from typing import Literal

from pydantic import BaseModel


class InsightRange(BaseModel):
    since: dt.datetime  # inclusive
    until: dt.datetime  # exclusive
    bucket: Literal["hour", "day"]  # hourly when the range is one day or less; UTC buckets
    workflow_id: uuid.UUID | None


class Kpi(BaseModel):
    value: float | None  # None when there is nothing to measure (no finished run, ...)
    previous: float | None  # the same measure over the previous period of equal length


class CostKpi(BaseModel):
    value: str  # decimal string, USD
    previous: str
    complete: bool  # False when some LLM call in the period had no known price


class OverviewKpis(BaseModel):
    runs: Kpi
    success_rate: Kpi  # completed / finished (completed + failed + cancelled)
    failed: Kpi
    p50_duration_ms: Kpi
    p95_duration_ms: Kpi
    total_tokens: Kpi
    estimated_cost_usd: CostKpi
    approvals_waiting: int  # pending right now (not tied to the period)


class SeriesPoint(BaseModel):
    start: dt.datetime  # bucket start (UTC)
    completed: int
    failed: int
    other: int  # pending, running, waiting for approval, cancelled
    total_tokens: int
    estimated_cost_usd: str


class TriggerCount(BaseModel):
    trigger_type: str
    runs: int


class Overview(BaseModel):
    range: InsightRange
    kpis: OverviewKpis
    series: list[SeriesPoint]
    triggers: list[TriggerCount]


class WorkflowRow(BaseModel):
    workflow_id: uuid.UUID
    name: str
    archived: bool
    runs: int
    failures: int
    success_rate: float | None
    p50_duration_ms: int | None
    p95_duration_ms: int | None
    prompt_tokens: int
    completion_tokens: int
    total_tokens: int
    estimated_cost_usd: str
    cost_complete: bool
    last_run_at: dt.datetime
    last_run_status: str
    sparkline: list[int]  # runs per bucket, aligned with the range's buckets


class WorkflowsInsight(BaseModel):
    range: InsightRange
    items: list[WorkflowRow]


class UsageRow(BaseModel):
    steps: int  # Steps that made LLM calls
    llm_calls: int
    prompt_tokens: int
    completion_tokens: int
    total_tokens: int
    estimated_cost_usd: str
    cost_complete: bool
    cost_share: float | None  # of the period's total estimated cost; None when it is zero
    avg_latency_ms: int | None  # average Step duration


class ModelRow(UsageRow):
    model: str  # "unknown" when the Step did not record one


class AgentRow(UsageRow):
    agent_id: uuid.UUID
    agent_name: str


class ModelsInsight(BaseModel):
    range: InsightRange
    models: list[ModelRow]
    agents: list[AgentRow]  # Steps that recorded an Agent Version


class StepMeasures(BaseModel):
    runs: int  # attempts (a retry is one more)
    failures: int
    failure_rate: float
    retries: int  # attempts after the first
    p50_duration_ms: int | None
    p95_duration_ms: int | None


class NodeRow(StepMeasures):
    workflow_id: uuid.UUID
    workflow_name: str
    node_id: str
    node_type: str  # "unknown" when the version's definition does not name it


class NodeTypeRow(StepMeasures):
    node_type: str


class StepsInsight(BaseModel):
    range: InsightRange
    nodes: list[NodeRow]
    node_types: list[NodeTypeRow]
    slowest: list[NodeRow]  # top 10 by p95 duration
    failing: list[NodeRow]  # top 10 by failures


class WorkflowRef(BaseModel):
    workflow_id: uuid.UUID
    name: str


class FailureGroup(BaseModel):
    reason: str  # the redacted failure reason with ids and numbers replaced
    count: int
    first_seen: dt.datetime
    last_seen: dt.datetime
    workflows: list[WorkflowRef]
    example_execution_ids: list[uuid.UUID]  # up to 3, newest first


class FailurePoint(BaseModel):
    start: dt.datetime
    failed: int
    finished: int
    failure_rate: float | None


class FailuresInsight(BaseModel):
    range: InsightRange
    groups: list[FailureGroup]
    trend: list[FailurePoint]


class ApprovalCounts(BaseModel):
    total: int
    pending: int
    approved: int
    rejected: int
    expired: int
    median_decision_ms: int | None  # approved and rejected ones: request to decision


class WorkflowApprovals(ApprovalCounts):
    workflow_id: uuid.UUID
    name: str


class ToolApprovals(ApprovalCounts):
    tool_name: str | None  # None: an Approval node, not a Sensitive tool call


class ApprovalsInsight(BaseModel):
    range: InsightRange
    totals: ApprovalCounts
    by_workflow: list[WorkflowApprovals]
    by_tool: list[ToolApprovals]
