"""The usage dashboard: aggregates over one organization's executions in a time window.

Only metadata and aggregates leave this service. Step and execution inputs and outputs can hold
private mail content: they are never read here (see ``app.repositories.insights``), and failure
reasons are redacted again before they are returned.
"""

import datetime as dt
import uuid
from collections import defaultdict
from decimal import Decimal
from typing import Any

from sqlalchemy import Row
from sqlalchemy.orm import Session

from agentflow_execution import redact_text
from app.repositories.insights import InsightsRepository, Window
from app.repositories.scoped import OrgScope
from app.schemas.insights import (
    AgentRow,
    ApprovalCounts,
    ApprovalsInsight,
    CostKpi,
    FailureGroup,
    FailurePoint,
    FailuresInsight,
    InsightRange,
    Kpi,
    ModelRow,
    ModelsInsight,
    NodeRow,
    NodeTypeRow,
    Overview,
    OverviewKpis,
    SeriesPoint,
    StepsInsight,
    ToolApprovals,
    TriggerCount,
    WorkflowApprovals,
    WorkflowRef,
    WorkflowRow,
    WorkflowsInsight,
)
from app.services.auth import Clock
from app.services.authorization import Permission, require
from app.services.errors import UnprocessableError

DEFAULT_DAYS = 7
MAX_RANGE = dt.timedelta(days=400)
HOURLY_UP_TO = dt.timedelta(days=1)
TOP = 10


def _ms(value: Any) -> int | None:  # noqa: ANN401 - a database number
    return None if value is None else round(float(value))


def _rate(part: int, whole: int) -> float | None:
    return part / whole if whole else None


def _money(value: Any) -> str:  # noqa: ANN401 - a database number
    return str(Decimal(value or 0))


class InsightsService:
    def __init__(self, session: Session, scope: OrgScope, clock: Clock) -> None:
        self._scope = scope
        self._clock = clock
        self._repo = InsightsRepository(session, scope)

    # --- the window ----------------------------------------------------------------------------

    def window(
        self, since: dt.datetime | None, until: dt.datetime | None, workflow_id: uuid.UUID | None
    ) -> Window:
        require(self._scope, Permission.EXECUTION_READ)
        end = _utc(until) if until is not None else self._clock()
        start = _utc(since) if since is not None else end - dt.timedelta(days=DEFAULT_DAYS)
        if end <= start:
            raise UnprocessableError("'to' must be after 'from'")
        if end - start > MAX_RANGE:
            raise UnprocessableError("the range can be at most 400 days")
        return Window(start, end, workflow_id, hourly=end - start <= HOURLY_UP_TO)

    @staticmethod
    def _range(w: Window) -> InsightRange:
        return InsightRange(
            since=w.since,
            until=w.until,
            bucket="hour" if w.hourly else "day",
            workflow_id=w.workflow_id,
        )

    @staticmethod
    def _buckets(w: Window) -> list[dt.datetime]:
        step = dt.timedelta(hours=1) if w.hourly else dt.timedelta(days=1)
        first = w.since.astimezone(dt.UTC).replace(minute=0, second=0, microsecond=0)
        if not w.hourly:
            first = first.replace(hour=0)
        out: list[dt.datetime] = []
        at = first
        while at < w.until:
            out.append(at)
            at += step
        return out

    # --- overview ------------------------------------------------------------------------------

    def overview(self, w: Window) -> Overview:
        previous = Window(w.since - (w.until - w.since), w.since, w.workflow_id, w.hourly)
        now, before = self._repo.run_stats(w), self._repo.run_stats(previous)
        use, used_before = self._repo.usage(w), self._repo.usage(previous)

        runs = {_key(r.bucket): r for r in self._repo.run_series(w)}
        usage = {_key(r.bucket): r for r in self._repo.usage_series(w)}
        series = []
        for start in self._buckets(w):
            r, u = runs.get(start), usage.get(start)
            series.append(
                SeriesPoint(
                    start=start,
                    completed=r.ok if r else 0,
                    failed=r.failed if r else 0,
                    other=r.other if r else 0,
                    total_tokens=int(u.prompt + u.completion) if u else 0,
                    estimated_cost_usd=_money(u.cost if u else 0),
                )
            )
        return Overview(
            range=self._range(w),
            kpis=OverviewKpis(
                runs=Kpi(value=now.runs, previous=before.runs),
                success_rate=Kpi(
                    value=_rate(now.ok, now.finished), previous=_rate(before.ok, before.finished)
                ),
                failed=Kpi(value=now.failed, previous=before.failed),
                p50_duration_ms=Kpi(value=_ms(now.p50), previous=_ms(before.p50)),
                p95_duration_ms=Kpi(value=_ms(now.p95), previous=_ms(before.p95)),
                total_tokens=Kpi(
                    value=int(use.prompt + use.completion),
                    previous=int(used_before.prompt + used_before.completion),
                ),
                estimated_cost_usd=CostKpi(
                    value=_money(use.cost),
                    previous=_money(used_before.cost),
                    complete=bool(use.complete),
                ),
                approvals_waiting=self._repo.approvals_waiting(w.workflow_id),
            ),
            series=series,
            triggers=[
                TriggerCount(trigger_type=r.trigger_type, runs=r.runs)
                for r in self._repo.by_trigger(w)
            ],
        )

    # --- workflows -----------------------------------------------------------------------------

    def workflows(self, w: Window) -> WorkflowsInsight:
        buckets = self._buckets(w)
        index = {b: i for i, b in enumerate(buckets)}
        lines: dict[uuid.UUID, list[int]] = defaultdict(lambda: [0] * len(buckets))
        for r in self._repo.workflow_series(w):
            i = index.get(_key(r.bucket))
            if i is not None:
                lines[r.workflow_id][i] = r.runs
        items = [
            WorkflowRow(
                workflow_id=r.workflow_id,
                name=r.name,
                archived=r.archived_at is not None,
                runs=r.runs,
                failures=r.failed,
                success_rate=_rate(r.ok, r.finished),
                p50_duration_ms=_ms(r.p50),
                p95_duration_ms=_ms(r.p95),
                prompt_tokens=int(r.prompt),
                completion_tokens=int(r.completion),
                total_tokens=int(r.prompt + r.completion),
                estimated_cost_usd=_money(r.cost),
                cost_complete=bool(r.complete),
                last_run_at=r.last_at,
                last_run_status=r.last_status,
                sparkline=lines[r.workflow_id],
            )
            for r in self._repo.workflow_stats(w)
        ]
        return WorkflowsInsight(range=self._range(w), items=items)

    # --- agents and models ---------------------------------------------------------------------

    def models(self, w: Window) -> ModelsInsight:
        total = Decimal(self._repo.usage(w).cost or 0)
        models = [ModelRow(model=r.model, **_usage(r, total)) for r in self._repo.model_usage(w)]
        agents = [
            AgentRow(agent_id=r.id, agent_name=r.name, **_usage(r, total))
            for r in self._repo.agent_usage(w)
        ]
        return ModelsInsight(range=self._range(w), models=models, agents=agents)

    # --- steps ---------------------------------------------------------------------------------

    def steps(self, w: Window) -> StepsInsight:
        nodes = [
            NodeRow(
                workflow_id=r.workflow_id,
                workflow_name=r.workflow_name,
                node_id=r.node_id,
                node_type=r.node_type,
                **_measures(r),
            )
            for r in self._repo.step_stats(w)
        ]
        types = [
            NodeTypeRow(node_type=r.node_type, **_measures(r))
            for r in self._repo.node_type_stats(w)
        ]
        slowest = sorted(
            (n for n in nodes if n.p95_duration_ms is not None),
            key=lambda n: (-(n.p95_duration_ms or 0), n.node_id),
        )[:TOP]
        failing = sorted(
            (n for n in nodes if n.failures > 0),
            key=lambda n: (-n.failures, -n.failure_rate, n.node_id),
        )[:TOP]
        return StepsInsight(
            range=self._range(w), nodes=nodes, node_types=types, slowest=slowest, failing=failing
        )

    # --- failures ------------------------------------------------------------------------------

    def failures(self, w: Window) -> FailuresInsight:
        rows = self._repo.failure_groups(w)
        ids = sorted({i for r in rows for i in r.workflow_ids if i is not None})
        names = self._repo.workflow_names(ids)
        groups = [
            FailureGroup(
                # Stored reasons are redacted by the worker; redact again in case a row was not.
                reason=redact_text(r.reason),
                count=r.count,
                first_seen=r.first_seen,
                last_seen=r.last_seen,
                workflows=[
                    WorkflowRef(workflow_id=i, name=names[i])
                    for i in sorted(
                        (i for i in r.workflow_ids if i in names), key=lambda i: names[i]
                    )
                ],
                example_execution_ids=list(r.examples or []),
            )
            for r in rows
        ]
        runs = {_key(r.bucket): r for r in self._repo.run_series(w)}
        trend = []
        for start in self._buckets(w):
            r = runs.get(start)
            failed, finished = (r.failed, r.finished) if r else (0, 0)
            trend.append(
                FailurePoint(
                    start=start,
                    failed=failed,
                    finished=finished,
                    failure_rate=_rate(failed, finished),
                )
            )
        return FailuresInsight(range=self._range(w), groups=groups, trend=trend)

    # --- approvals -----------------------------------------------------------------------------

    def approvals(self, w: Window) -> ApprovalsInsight:
        return ApprovalsInsight(
            range=self._range(w),
            totals=ApprovalCounts(**_approval_counts(self._repo.approval_totals(w))),
            by_workflow=[
                WorkflowApprovals(workflow_id=r.workflow_id, name=r.name, **_approval_counts(r))
                for r in self._repo.approvals_by_workflow(w)
            ],
            by_tool=[
                ToolApprovals(tool_name=r.tool or None, **_approval_counts(r))
                for r in self._repo.approvals_by_tool(w)
            ],
        )


def _utc(value: dt.datetime) -> dt.datetime:
    return value.replace(tzinfo=dt.UTC) if value.tzinfo is None else value


def _key(bucket: dt.datetime) -> dt.datetime:
    """A bucket from ``date_trunc`` over UTC wall time (naive) as an aware UTC datetime."""
    return bucket.replace(tzinfo=dt.UTC) if bucket.tzinfo is None else bucket.astimezone(dt.UTC)


def _usage(r: Row[Any], total_cost: Decimal) -> dict[str, Any]:
    cost = Decimal(r.cost or 0)
    return {
        "steps": r.steps,
        "llm_calls": int(r.calls),
        "prompt_tokens": int(r.prompt),
        "completion_tokens": int(r.completion),
        "total_tokens": int(r.prompt + r.completion),
        "estimated_cost_usd": str(cost),
        "cost_complete": bool(r.complete),
        "cost_share": float(cost / total_cost) if total_cost else None,
        "avg_latency_ms": _ms(r.avg_ms),
    }


def _measures(r: Row[Any]) -> dict[str, Any]:
    return {
        "runs": r.runs,
        "failures": r.failures,
        "failure_rate": r.failures / r.runs if r.runs else 0.0,
        "retries": r.retries,
        "p50_duration_ms": _ms(r.p50),
        "p95_duration_ms": _ms(r.p95),
    }


def _approval_counts(r: Row[Any]) -> dict[str, Any]:
    return {
        "total": r.total,
        "pending": r.pending,
        "approved": r.approved,
        "rejected": r.rejected,
        "expired": r.expired,
        "median_decision_ms": _ms(r.median_ms),
    }
