"""SQL aggregates behind the usage dashboard (one organization, one time window).

Every query starts from the organization's own executions created in the window (optionally of
one workflow), so nothing of another organization is ever counted. Only metadata (statuses,
times, node ids, names) and the usage counters the worker records on a Step's ``details`` are
read. Step and execution inputs and outputs hold private mail content: no query here selects
them, and nothing derived from them leaves these aggregates.
"""

import datetime as dt
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from sqlalchemy import (
    Numeric,
    Row,
    Select,
    Subquery,
    and_,
    case,
    cast,
    column,
    false,
    func,
    literal,
    select,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID, aggregate_order_by
from sqlalchemy.orm import Session
from sqlalchemy.sql.elements import ColumnElement

from app.models import (
    AgentDefinition,
    AgentVersion,
    ApprovalRequest,
    ExecutionStep,
    Workflow,
    WorkflowExecution,
    WorkflowVersion,
)
from app.models.enums import ApprovalStatus, ExecutionStatus, StepStatus
from app.repositories.scoped import OrgScope

COMPLETED = ExecutionStatus.COMPLETED.value
FAILED = ExecutionStatus.FAILED.value
FINISHED = (COMPLETED, FAILED, ExecutionStatus.CANCELLED.value)
UUID_PATTERN = "^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$"
DECIMAL_PATTERN = r"^[0-9]+(\.[0-9]+)?([eE][-+]?[0-9]+)?$"
GROUP_LIMIT = 1000  # the most groups (workflows, nodes, reasons) one view aggregates
MAX_REASON = 300  # characters of a normalised failure reason


@dataclass(frozen=True)
class Window:
    since: dt.datetime
    until: dt.datetime  # exclusive
    workflow_id: uuid.UUID | None = None
    hourly: bool = False


# --- usage counters on a Step's details (never its input or output) ----------------------------


def _counter(key: str) -> ColumnElement[Any]:
    """A usage counter as a whole number; anything malformed counts as 0 (as in the execution
    views), so one bad row cannot fail the dashboard."""
    value = ExecutionStep.details[key]
    return case(
        (
            func.jsonb_typeof(value) == "number",
            func.greatest(func.floor(cast(value.astext, Numeric)), 0),
        ),
        else_=0,
    )


HAS_USAGE = ExecutionStep.details.has_key("prompt_tokens")
PROMPT = _counter("prompt_tokens")
COMPLETION = _counter("completion_tokens")
CALLS = _counter("llm_calls")
_COST_TEXT = ExecutionStep.details["estimated_cost_usd"].astext
COST_KNOWN = func.coalesce(_COST_TEXT.regexp_match(DECIMAL_PATTERN), false())
COST = case((COST_KNOWN, cast(_COST_TEXT, Numeric)), else_=0)
STEP_MS = func.extract("epoch", ExecutionStep.finished_at - ExecutionStep.started_at) * 1000
RUN_MS = func.extract("epoch", WorkflowExecution.finished_at - WorkflowExecution.started_at) * 1000


def usage_columns() -> list[ColumnElement[Any]]:
    """Sums over usage-bearing Steps (filter the rows with ``HAS_USAGE``)."""
    return [
        func.count().label("steps"),
        func.coalesce(func.sum(CALLS), 0).label("calls"),
        func.coalesce(func.sum(PROMPT), 0).label("prompt"),
        func.coalesce(func.sum(COMPLETION), 0).label("completion"),
        func.coalesce(func.sum(COST), 0).label("cost"),
        func.coalesce(func.bool_and(COST_KNOWN), True).label("complete"),
    ]


def _p(fraction: float, value: ColumnElement[Any]) -> ColumnElement[Any]:
    return func.percentile_cont(fraction).within_group(value)


class InsightsRepository:
    def __init__(self, session: Session, scope: OrgScope) -> None:
        self.session = session
        self.org = scope.organization_id

    # --- building blocks -----------------------------------------------------------------------

    def runs(self, w: Window) -> Subquery:
        """The organization's executions created in the window: metadata columns only."""
        query = select(
            WorkflowExecution.id,
            WorkflowExecution.workflow_id,
            WorkflowExecution.workflow_version_id,
            WorkflowExecution.status,
            WorkflowExecution.trigger_type,
            WorkflowExecution.created_at,
            RUN_MS.label("ms"),
        ).where(
            WorkflowExecution.organization_id == self.org,
            WorkflowExecution.created_at >= w.since,
            WorkflowExecution.created_at < w.until,
        )
        if w.workflow_id is not None:
            query = query.where(WorkflowExecution.workflow_id == w.workflow_id)
        return query.subquery("runs")

    def _steps(self, runs: Subquery, *columns: Any) -> Select[Any]:  # noqa: ANN401
        return (
            select(*columns)
            .select_from(ExecutionStep)
            .join(
                runs,
                and_(
                    ExecutionStep.organization_id == self.org,
                    ExecutionStep.execution_id == runs.c.id,
                ),
            )
        )

    def _bucket(self, column: ColumnElement[Any], w: Window) -> ColumnElement[Any]:
        return func.date_trunc("hour" if w.hourly else "day", func.timezone("UTC", column))

    def _named(self, workflow_id: ColumnElement[Any]) -> ColumnElement[bool]:
        return and_(Workflow.id == workflow_id, Workflow.organization_id == self.org)

    # --- overview ------------------------------------------------------------------------------

    def run_stats(self, w: Window) -> Row[Any]:
        r = self.runs(w)
        finished = r.c.status.in_(FINISHED)
        return self.session.execute(
            select(
                func.count().label("runs"),
                func.count().filter(r.c.status == COMPLETED).label("ok"),
                func.count().filter(r.c.status == FAILED).label("failed"),
                func.count().filter(finished).label("finished"),
                _p(0.5, r.c.ms).filter(finished).label("p50"),
                _p(0.95, r.c.ms).filter(finished).label("p95"),
            )
        ).one()

    def usage(self, w: Window) -> Row[Any]:
        r = self.runs(w)
        return self.session.execute(self._steps(r, *usage_columns()).where(HAS_USAGE)).one()

    def run_series(self, w: Window) -> Sequence[Row[Any]]:
        r = self.runs(w)
        bucket = self._bucket(r.c.created_at, w).label("bucket")
        return self.session.execute(
            select(
                bucket,
                func.count().filter(r.c.status == COMPLETED).label("ok"),
                func.count().filter(r.c.status == FAILED).label("failed"),
                func.count().filter(r.c.status.not_in([COMPLETED, FAILED])).label("other"),
                func.count().filter(r.c.status.in_(FINISHED)).label("finished"),
            )
            .group_by(bucket)
            .order_by(bucket)
        ).all()

    def usage_series(self, w: Window) -> Sequence[Row[Any]]:
        r = self.runs(w)
        bucket = self._bucket(r.c.created_at, w).label("bucket")
        return self.session.execute(
            self._steps(r, bucket, *usage_columns()).where(HAS_USAGE).group_by(bucket)
        ).all()

    def by_trigger(self, w: Window) -> Sequence[Row[Any]]:
        r = self.runs(w)
        return self.session.execute(
            select(r.c.trigger_type, func.count().label("runs"))
            .group_by(r.c.trigger_type)
            .order_by(func.count().desc(), r.c.trigger_type)
        ).all()

    def approvals_waiting(self, workflow_id: uuid.UUID | None) -> int:
        """Approvals pending right now (not tied to the window)."""
        query = (
            select(func.count())
            .select_from(ApprovalRequest)
            .where(
                ApprovalRequest.organization_id == self.org,
                ApprovalRequest.status == ApprovalStatus.PENDING.value,
            )
        )
        if workflow_id is not None:
            query = query.join(
                WorkflowExecution,
                and_(
                    WorkflowExecution.id == ApprovalRequest.execution_id,
                    WorkflowExecution.organization_id == self.org,
                ),
            ).where(WorkflowExecution.workflow_id == workflow_id)
        return int(self.session.scalar(query) or 0)

    # --- workflows -----------------------------------------------------------------------------

    def workflow_stats(self, w: Window) -> Sequence[Row[Any]]:
        r = self.runs(w)
        finished = r.c.status.in_(FINISHED)
        last = (
            select(r.c.workflow_id, r.c.status, r.c.created_at)
            .distinct(r.c.workflow_id)
            .order_by(r.c.workflow_id, r.c.created_at.desc(), r.c.id.desc())
            .subquery("last")
        )
        stats = (
            select(
                r.c.workflow_id,
                func.count().label("runs"),
                func.count().filter(r.c.status == COMPLETED).label("ok"),
                func.count().filter(r.c.status == FAILED).label("failed"),
                func.count().filter(finished).label("finished"),
                _p(0.5, r.c.ms).filter(finished).label("p50"),
                _p(0.95, r.c.ms).filter(finished).label("p95"),
            )
            .where(r.c.workflow_id.is_not(None))
            .group_by(r.c.workflow_id)
            .subquery("stats")
        )
        usage = (
            self._steps(r, r.c.workflow_id, *usage_columns())
            .where(HAS_USAGE, r.c.workflow_id.is_not(None))
            .group_by(r.c.workflow_id)
            .subquery("usage")
        )
        return self.session.execute(
            select(
                stats,
                Workflow.name,
                Workflow.archived_at,
                last.c.status.label("last_status"),
                last.c.created_at.label("last_at"),
                func.coalesce(usage.c.prompt, 0).label("prompt"),
                func.coalesce(usage.c.completion, 0).label("completion"),
                func.coalesce(usage.c.cost, 0).label("cost"),
                func.coalesce(usage.c.complete, True).label("complete"),
            )
            .join(Workflow, self._named(stats.c.workflow_id))
            .join(last, last.c.workflow_id == stats.c.workflow_id)
            .outerjoin(usage, usage.c.workflow_id == stats.c.workflow_id)
            .order_by(stats.c.runs.desc(), Workflow.name)
            .limit(GROUP_LIMIT)
        ).all()

    def workflow_series(self, w: Window) -> Sequence[Row[Any]]:
        r = self.runs(w)
        bucket = self._bucket(r.c.created_at, w).label("bucket")
        return self.session.execute(
            select(r.c.workflow_id, bucket, func.count().label("runs"))
            .where(r.c.workflow_id.is_not(None))
            .group_by(r.c.workflow_id, bucket)
        ).all()

    # --- agents and models ---------------------------------------------------------------------

    def model_usage(self, w: Window) -> Sequence[Row[Any]]:
        r = self.runs(w)
        model = func.coalesce(
            func.nullif(func.left(ExecutionStep.details["model"].astext, 100), ""), "unknown"
        ).label("model")
        return self.session.execute(
            self._steps(r, model, *usage_columns(), func.avg(STEP_MS).label("avg_ms"))
            .where(HAS_USAGE)
            .group_by(model)
            .order_by(func.sum(COST).desc(), func.sum(PROMPT + COMPLETION).desc(), model)
            .limit(GROUP_LIMIT)
        ).all()

    def agent_usage(self, w: Window) -> Sequence[Row[Any]]:
        """Usage per Agent, through the Agent Version id the worker records on an agent Step."""
        r = self.runs(w)
        raw = ExecutionStep.details["agent_version_id"].astext
        version_id = case(
            (func.coalesce(raw.regexp_match(UUID_PATTERN), false()), cast(raw, UUID)),
            else_=literal(None, UUID),
        )
        return self.session.execute(
            self._steps(
                r,
                AgentDefinition.id,
                AgentDefinition.name,
                *usage_columns(),
                func.avg(STEP_MS).label("avg_ms"),
            )
            .join(
                AgentVersion,
                and_(AgentVersion.id == version_id, AgentVersion.organization_id == self.org),
            )
            .join(
                AgentDefinition,
                and_(
                    AgentDefinition.id == AgentVersion.agent_id,
                    AgentDefinition.organization_id == self.org,
                ),
            )
            .where(HAS_USAGE)
            .group_by(AgentDefinition.id, AgentDefinition.name)
            .order_by(func.sum(COST).desc(), func.sum(PROMPT + COMPLETION).desc())
            .limit(GROUP_LIMIT)
        ).all()

    # --- steps ---------------------------------------------------------------------------------

    def _typed_steps(self, w: Window) -> Subquery:
        """Started Steps of the window's workflow runs, with their duration and node type. The
        type comes from the definition of the exact version the run used."""
        r = self.runs(w)
        nodes = (
            func.jsonb_array_elements(
                func.coalesce(WorkflowVersion.definition["nodes"], cast("[]", JSONB))
            )
            .table_valued(column("value", JSONB))
            .lateral("node")
        )
        node_type = (
            select(func.left(nodes.c.value["type"].astext, 100))
            .select_from(WorkflowVersion)
            .join(nodes, literal(True))
            .where(
                WorkflowVersion.id == r.c.workflow_version_id,
                WorkflowVersion.organization_id == self.org,
                nodes.c.value["id"].astext == ExecutionStep.node_id,
            )
            .limit(1)
            .scalar_subquery()
        )
        return (
            self._steps(
                r,
                r.c.workflow_id,
                ExecutionStep.node_id,
                ExecutionStep.attempt,
                ExecutionStep.status,
                case((ExecutionStep.finished_at.is_not(None), STEP_MS), else_=literal(None)).label(
                    "ms"
                ),
                func.coalesce(node_type, "unknown").label("node_type"),
            )
            .where(r.c.workflow_id.is_not(None), ExecutionStep.started_at.is_not(None))
            .subquery("typed")
        )

    @staticmethod
    def _step_measures(t: Subquery) -> list[ColumnElement[Any]]:
        return [
            func.count().label("runs"),
            func.count().filter(t.c.status == StepStatus.FAILED.value).label("failures"),
            func.count().filter(t.c.attempt > 1).label("retries"),
            _p(0.5, t.c.ms).label("p50"),
            _p(0.95, t.c.ms).label("p95"),
        ]

    def step_stats(self, w: Window) -> Sequence[Row[Any]]:
        """Per (workflow, node): attempts, failures, retries and duration percentiles."""
        t = self._typed_steps(w)
        return self.session.execute(
            select(
                t.c.workflow_id,
                Workflow.name.label("workflow_name"),
                t.c.node_id,
                func.min(t.c.node_type).label("node_type"),
                *self._step_measures(t),
            )
            .join(Workflow, self._named(t.c.workflow_id))
            .group_by(t.c.workflow_id, Workflow.name, t.c.node_id)
            .order_by(func.count().desc(), t.c.node_id)
            .limit(GROUP_LIMIT)
        ).all()

    def node_type_stats(self, w: Window) -> Sequence[Row[Any]]:
        """The same measures per node type (percentiles over all of the type's attempts)."""
        t = self._typed_steps(w)
        return self.session.execute(
            select(t.c.node_type, *self._step_measures(t))
            .group_by(t.c.node_type)
            .order_by(func.count().desc(), t.c.node_type)
            .limit(GROUP_LIMIT)
        ).all()

    # --- failures ------------------------------------------------------------------------------

    def failure_groups(self, w: Window) -> Sequence[Row[Any]]:
        """Failed runs grouped by their failure reason with ids and numbers taken out. The reason
        is the error's message or type, which the worker redacts before it stores them."""
        raw = func.coalesce(
            func.nullif(WorkflowExecution.error["message"].astext, ""),
            func.nullif(WorkflowExecution.error["type"].astext, ""),
            "unknown failure",
        )
        no_ids = func.regexp_replace(
            raw, "[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}",
            "<id>", "g",
        )  # fmt: skip
        no_hex = func.regexp_replace(no_ids, r"\m[0-9a-fA-F]*[0-9][0-9a-fA-F]{7,}\M", "<id>", "g")
        no_numbers = func.regexp_replace(no_hex, "[0-9]+", "#", "g")
        reason = func.left(func.trim(func.regexp_replace(no_numbers, r"\s+", " ", "g")), MAX_REASON)
        failed = select(
            WorkflowExecution.id,
            WorkflowExecution.workflow_id,
            WorkflowExecution.created_at,
            reason.label("reason"),
        ).where(
            WorkflowExecution.organization_id == self.org,
            WorkflowExecution.status == FAILED,
            WorkflowExecution.created_at >= w.since,
            WorkflowExecution.created_at < w.until,
        )
        if w.workflow_id is not None:
            failed = failed.where(WorkflowExecution.workflow_id == w.workflow_id)
        f = failed.subquery("failed")
        examples = func.array_agg(aggregate_order_by(f.c.id, f.c.created_at.desc()))
        return self.session.execute(
            select(
                f.c.reason,
                func.count().label("count"),
                func.min(f.c.created_at).label("first_seen"),
                func.max(f.c.created_at).label("last_seen"),
                func.array_agg(func.distinct(f.c.workflow_id)).label("workflow_ids"),
                examples[1:3].label("examples"),
            )
            .group_by(f.c.reason)
            .order_by(func.count().desc(), func.max(f.c.created_at).desc())
            .limit(GROUP_LIMIT)
        ).all()

    def workflow_names(self, ids: Sequence[uuid.UUID]) -> dict[uuid.UUID, str]:
        if not ids:
            return {}
        rows = self.session.execute(
            select(Workflow.id, Workflow.name).where(
                Workflow.organization_id == self.org, Workflow.id.in_(ids)
            )
        ).all()
        return {row.id: row.name for row in rows}

    # --- approvals -----------------------------------------------------------------------------

    def _approvals(self, w: Window) -> Subquery:
        decided = ApprovalRequest.status.in_(
            [ApprovalStatus.APPROVED.value, ApprovalStatus.REJECTED.value]
        )
        query = (
            select(
                ApprovalRequest.status,
                func.coalesce(func.left(ApprovalRequest.tool_name, 100), "").label("tool"),
                WorkflowExecution.workflow_id,
                case(
                    (
                        decided,
                        func.extract(
                            "epoch", ApprovalRequest.decided_at - ApprovalRequest.created_at
                        )
                        * 1000,
                    ),
                    else_=literal(None),
                ).label("decision_ms"),
            )
            .select_from(ApprovalRequest)
            .join(
                WorkflowExecution,
                and_(
                    WorkflowExecution.id == ApprovalRequest.execution_id,
                    WorkflowExecution.organization_id == self.org,
                ),
            )
            .where(
                ApprovalRequest.organization_id == self.org,
                ApprovalRequest.created_at >= w.since,
                ApprovalRequest.created_at < w.until,
            )
        )
        if w.workflow_id is not None:
            query = query.where(WorkflowExecution.workflow_id == w.workflow_id)
        return query.subquery("approvals")

    @staticmethod
    def _approval_counts(a: Subquery) -> list[ColumnElement[Any]]:
        return [
            func.count().label("total"),
            *(func.count().filter(a.c.status == s.value).label(s.value) for s in ApprovalStatus),
            _p(0.5, a.c.decision_ms).label("median_ms"),
        ]

    def approval_totals(self, w: Window) -> Row[Any]:
        a = self._approvals(w)
        return self.session.execute(select(*self._approval_counts(a))).one()

    def approvals_by_workflow(self, w: Window) -> Sequence[Row[Any]]:
        a = self._approvals(w)
        return self.session.execute(
            select(a.c.workflow_id, Workflow.name, *self._approval_counts(a))
            .join(Workflow, self._named(a.c.workflow_id))
            .group_by(a.c.workflow_id, Workflow.name)
            .order_by(func.count().desc(), Workflow.name)
            .limit(GROUP_LIMIT)
        ).all()

    def approvals_by_tool(self, w: Window) -> Sequence[Row[Any]]:
        a = self._approvals(w)
        return self.session.execute(
            select(a.c.tool, *self._approval_counts(a))
            .group_by(a.c.tool)
            .order_by(func.count().desc(), a.c.tool)
            .limit(GROUP_LIMIT)
        ).all()


__all__ = ["InsightsRepository", "Window"]
