import datetime as dt
import uuid
from collections import defaultdict
from collections.abc import Callable, Iterable, Mapping, Sequence
from decimal import Decimal, InvalidOperation
from typing import Any, Protocol, runtime_checkable

from sqlalchemy import select
from sqlalchemy.orm import Session

from agentflow_execution import (
    ErrorType,
    ExecutionRequest,
    WorkflowOutcome,
    reconciled_terminal,
    redact,
    workflow_id_for,
)
from app.models import ExecutionEvent, ExecutionStep, WorkflowExecution, WorkflowSchedule
from app.models.enums import ActorType, ExecutionStatus, TriggerType
from app.repositories.scoped import (
    AuditLogRepository,
    ExecutionEventRepository,
    ExecutionStepRepository,
    OrgScope,
    WorkflowExecutionRepository,
    WorkflowRepository,
    WorkflowVersionRepository,
)
from app.schemas.executions import (
    EventPage,
    EventResponse,
    ExecutionCreate,
    ExecutionPage,
    ExecutionResponse,
    StepPage,
    StepResponse,
    UsageSummary,
)
from app.services.auth import Clock
from app.services.authorization import Permission, require
from app.services.errors import ConflictError, DispatchError, NotFoundError
from app.services.pagination import (
    decode_seq_cursor,
    decode_time_cursor,
    encode_seq_cursor,
    encode_time_cursor,
)
from app.services.quotas import QuotaService

TERMINAL = {ExecutionStatus.COMPLETED, ExecutionStatus.FAILED, ExecutionStatus.CANCELLED}


class ExecutionDispatcher(Protocol):
    """How the API talks to the execution engine. It is only ever a client: it starts and
    cancels workflows, and never runs workflow or activity code (that lives in apps/worker)."""

    def start(self, request: ExecutionRequest) -> None:
        """Idempotent: starting an already started execution is not an error."""
        ...

    def cancel(self, workflow_id: str) -> bool:
        """Request cancellation. False if the engine has no such workflow (never started)."""
        ...


@runtime_checkable
class WorkflowInspector(Protocol):
    """Optional capability of a dispatcher: ask the engine whether a workflow id exists. Used to
    resolve an ambiguous start (a timeout may come after the engine accepted the workflow)."""

    def is_started(self, workflow_id: str) -> bool: ...


@runtime_checkable
class OutcomeInspector(Protocol):
    """Optional capability of a dispatcher: what Temporal says became of an execution's workflow."""

    def workflow_outcome(self, workflow_id: str) -> WorkflowOutcome: ...


class ExecutionService:
    """Starting, reading and cancelling executions of one organization."""

    def __init__(
        self,
        session: Session,
        scope: OrgScope,
        clock: Clock,
        dispatcher: ExecutionDispatcher,
        timeout_seconds: int,
    ) -> None:
        self._db = session
        self._scope = scope
        self._clock = clock
        self._dispatcher = dispatcher
        self._timeout_seconds = timeout_seconds
        self._executions = WorkflowExecutionRepository(session, scope)
        self._steps = ExecutionStepRepository(session, scope)
        self._events = ExecutionEventRepository(session, scope)
        self._workflows = WorkflowRepository(session, scope)
        self._versions = WorkflowVersionRepository(session, scope)
        self._audit = AuditLogRepository(session, scope)
        self._quotas = QuotaService(session, scope.organization_id, clock)

    def start(self, body: ExecutionCreate, trace_id: str | None = None) -> ExecutionResponse:
        require(self._scope, Permission.EXECUTION_RUN)
        workflow = self._workflows.get(body.workflow_id)
        if workflow is None:
            raise NotFoundError("workflow")
        if workflow.archived_at is not None:
            raise ConflictError("archived workflows cannot be run")
        version_id = self._resolve_version(body)
        return self.launch(workflow.id, version_id, body.input, trace_id=trace_id)

    def run_schedule_now(
        self, schedule: WorkflowSchedule, trace_id: str | None = None
    ) -> ExecutionResponse:
        """Run a schedule's workflow once, by hand, with the schedule's pinned version and input.

        Same path as any manual execution (ADR-011); the row is linked to the schedule so it
        appears in the schedule's history.
        """
        require(self._scope, Permission.EXECUTION_RUN)
        workflow = self._workflows.get(schedule.workflow_id)
        if workflow is None:
            raise NotFoundError("workflow")
        if workflow.archived_at is not None:
            raise ConflictError("archived workflows cannot be run")
        version_id = schedule.workflow_version_id or self._latest_version(workflow.id)
        return self.launch(
            workflow.id, version_id, schedule.input, schedule_id=schedule.id, trace_id=trace_id
        )

    def launch(
        self,
        workflow_id: uuid.UUID,
        version_id: uuid.UUID,
        trigger_input: dict[str, Any],
        *,
        schedule_id: uuid.UUID | None = None,
        trace_id: str | None = None,
        webhook_id: uuid.UUID | None = None,
        before_commit: Callable[[WorkflowExecution], None] | None = None,
    ) -> ExecutionResponse:
        """Admit, record and dispatch one execution.

        ``webhook_id`` marks a start by an incoming webhook (ADR-028): the trigger type is
        ``webhook``, there is no creator user and the audit entry names the webhook as the
        principal. ``before_commit`` runs on the new row inside the same transaction, so a caller
        can tie its own rows (the webhook delivery claim) to the execution atomically.
        """
        # Manual and run-now starts are admitted here (this locks the subscription row until the
        # commit below). Scheduled fires do not pass through the API: the worker admits them
        # itself with the same ``quota.execution_refusal`` when it records the fire (ADR-015).
        self._quotas.admit_execution()
        execution_id = uuid.uuid4()
        trigger_type = TriggerType.WEBHOOK if webhook_id else TriggerType.MANUAL
        row = self._executions.add(
            id=execution_id,
            workflow_id=workflow_id,
            workflow_version_id=version_id,
            trigger_type=trigger_type.value,
            temporal_workflow_id=workflow_id_for(execution_id),
            status=ExecutionStatus.PENDING.value,
            input=trigger_input,
            created_by_id=None if webhook_id else self._scope.user_id,
            schedule_id=schedule_id,
            webhook_id=webhook_id,
            trace_id=trace_id,
        )
        if webhook_id is not None:
            self._audit.add(
                actor_user_id=None,
                actor_type=ActorType.SYSTEM.value,
                action="execution.started",
                resource_type="workflow_execution",
                resource_id=row.id,
                details={"webhook_id": str(webhook_id), "trace_id": trace_id},
            )
        else:
            self._audit.record(
                "execution.started",
                "workflow_execution",
                resource_id=row.id,
                details={"trace_id": trace_id},
            )
        if before_commit is not None:
            before_commit(row)
        self._db.commit()  # the row exists before the workflow does, so workers always find it
        request = ExecutionRequest(
            organization_id=self._scope.organization_id,
            execution_id=execution_id,
            workflow_id=workflow_id,
            workflow_version_id=version_id,
            trigger_type=trigger_type.value,
            trigger_input=trigger_input,
            timeout_seconds=self._timeout_seconds,
            trace_id=trace_id,
        )
        try:
            self._dispatcher.start(request)
        except Exception as exc:
            # The start may have succeeded even though the call failed (a timeout after the
            # engine accepted it): ask before failing, so no workflow runs behind a FAILED row.
            started = self._workflow_started(row.temporal_workflow_id)
            if started is True:
                return self._response(row)  # it runs; its worker moves the row on from PENDING
            if started is None:
                # Cannot tell: leave the row PENDING; reconciliation settles it from Temporal.
                raise DispatchError("could not confirm the execution was started") from exc
            row.status = ExecutionStatus.FAILED.value
            row.error = {
                "type": ErrorType.DISPATCH_FAILED.value,
                "message": "the execution engine could not be reached",
            }
            row.started_at = row.finished_at = self._clock()
            self._db.commit()
            raise DispatchError("could not start the execution") from exc
        return self._response(row)

    def reconcile_open_executions(self, *, grace_seconds: float = 600.0) -> list[uuid.UUID]:
        """Close this organization's open executions whose Temporal workflow is closed or missing
        (terminated, timed out, retention lost): the row takes the matching terminal state with a
        recorded reason. Rows younger than ``grace_seconds`` are left to their dispatch. Returns
        the ids that were moved. The worker runs the same reconciliation for all organizations."""
        require(self._scope, Permission.EXECUTION_RUN)
        if not isinstance(self._dispatcher, OutcomeInspector):
            return []
        cutoff = self._clock() - dt.timedelta(seconds=grace_seconds)
        rows = self._db.scalars(
            select(WorkflowExecution).where(
                WorkflowExecution.organization_id == self._scope.organization_id,
                WorkflowExecution.status.not_in([s.value for s in TERMINAL]),
                WorkflowExecution.created_at < cutoff,
            )
        ).all()
        moved: list[uuid.UUID] = []
        for row in rows:
            terminal = reconciled_terminal(
                self._dispatcher.workflow_outcome(row.temporal_workflow_id)
            )
            if terminal is None:
                continue
            status, error = terminal
            row.status = status.value
            row.error = error
            row.started_at = row.started_at or self._clock()
            row.finished_at = self._clock()
            moved.append(row.id)
        self._db.commit()
        return moved

    def _workflow_started(self, temporal_workflow_id: str) -> bool | None:
        """True/False when the engine says; None when it cannot be asked or does not answer. A
        dispatcher that cannot inspect keeps the earlier behaviour (False: the start failed)."""
        if not isinstance(self._dispatcher, WorkflowInspector):
            return False
        try:
            return self._dispatcher.is_started(temporal_workflow_id)
        except Exception:  # noqa: BLE001 - any failure to ask means "unknown"
            return None

    def get(self, execution_id: uuid.UUID) -> ExecutionResponse:
        require(self._scope, Permission.EXECUTION_READ)
        return self._response(self._load(execution_id), with_steps=True)

    def cancel(self, execution_id: uuid.UUID) -> ExecutionResponse:
        require(self._scope, Permission.EXECUTION_RUN)
        row = self._load(execution_id)
        if ExecutionStatus(row.status) in TERMINAL:
            raise ConflictError("execution already finished")
        try:
            found = self._dispatcher.cancel(row.temporal_workflow_id)
        except Exception as exc:
            raise DispatchError("could not cancel the execution") from exc
        if not found and row.status == ExecutionStatus.PENDING.value:
            # The workflow was never started (e.g. the API died after saving the row).
            row.status = ExecutionStatus.CANCELLED.value
            row.started_at = row.finished_at = self._clock()
        self._audit.record("execution.cancel_requested", "workflow_execution", resource_id=row.id)
        self._db.commit()
        self._db.refresh(row)
        return self._response(row, with_steps=True)

    def _resolve_version(self, body: ExecutionCreate) -> uuid.UUID:
        if body.version_id is not None:
            version = self._versions.get(body.version_id)
            if version is None or version.workflow_id != body.workflow_id:
                raise NotFoundError("workflow version")
            return version.id
        return self._latest_version(body.workflow_id)

    def _latest_version(self, workflow_id: uuid.UUID) -> uuid.UUID:
        versions = self._versions.list_for_workflow(workflow_id)
        if not versions:
            raise ConflictError("workflow has no versions to run")
        return versions[-1].id

    def _load(self, execution_id: uuid.UUID) -> WorkflowExecution:
        row = self._executions.get(execution_id)
        if row is None:
            raise NotFoundError("execution")
        return row

    def history(
        self, schedule_id: uuid.UUID, *, limit: int, offset: int
    ) -> list[ExecutionResponse]:
        require(self._scope, Permission.EXECUTION_READ)
        rows = self._executions.list_for_schedule(schedule_id, limit=limit, offset=offset)
        return [self._response(row) for row in rows]

    # --- history, logs and usage (ADR-016) -----------------------------------------------------

    def list_history(
        self,
        *,
        limit: int,
        cursor: str | None,
        status: str | None,
        workflow_id: uuid.UUID | None,
    ) -> ExecutionPage:
        require(self._scope, Permission.EXECUTION_READ)
        after = decode_time_cursor(cursor) if cursor else None
        rows = self._executions.page(
            limit=limit, after=after, status=status, workflow_id=workflow_id
        )
        page = rows[:limit]
        usage = self._usage_by_execution([r.id for r in page])
        return ExecutionPage(
            items=[self._response(r, usage=usage.get(r.id) or _sum_usage([])) for r in page],
            next_cursor=(
                encode_time_cursor(page[-1].created_at, page[-1].id)
                if len(rows) > limit and page
                else None
            ),
        )

    def list_steps(
        self, execution_id: uuid.UUID, *, limit: int, cursor: str | None, node_id: str | None
    ) -> StepPage:
        require(self._scope, Permission.EXECUTION_READ)
        self._load(execution_id)
        after = decode_time_cursor(cursor) if cursor else None
        rows = self._steps.page_for_execution(
            execution_id, limit=limit, after=after, node_id=node_id
        )
        page = rows[:limit]
        return StepPage(
            items=[_step_response(s) for s in page],
            next_cursor=(
                encode_time_cursor(page[-1].created_at, page[-1].id)
                if len(rows) > limit and page
                else None
            ),
        )

    def list_logs(
        self,
        execution_id: uuid.UUID,
        *,
        limit: int,
        cursor: str | None,
        level: str | None,
        node_id: str | None,
    ) -> EventPage:
        require(self._scope, Permission.EXECUTION_READ)
        self._load(execution_id)
        after = decode_seq_cursor(cursor) if cursor else 0
        rows = self._events.after(execution_id, after, limit=limit, level=level, node_id=node_id)
        page = rows[:limit]
        return EventPage(
            items=[event_response(e) for e in page],
            next_cursor=encode_seq_cursor(page[-1].seq) if len(rows) > limit and page else None,
        )

    def _usage_by_execution(self, ids: Iterable[uuid.UUID]) -> dict[uuid.UUID, UsageSummary]:
        grouped: dict[uuid.UUID, list[UsageSummary]] = defaultdict(list)
        for execution_id, details in self._steps.details_for(ids):
            usage = _step_usage(details)
            if usage is not None:
                grouped[execution_id].append(usage)
        return {eid: _sum_usage(parts) for eid, parts in grouped.items()}

    def _response(
        self,
        row: WorkflowExecution,
        *,
        with_steps: bool = False,
        usage: UsageSummary | None = None,
    ) -> ExecutionResponse:
        steps = list(self._steps.list_for_execution(row.id)) if with_steps else []
        if with_steps:
            usage = _sum_usage([u for s in steps if (u := _step_usage(s.details)) is not None])
        error = redact(row.error) if row.error is not None else None
        return ExecutionResponse(
            id=row.id,
            workflow_id=row.workflow_id,
            workflow_version_id=row.workflow_version_id,
            agent_id=row.agent_id,
            trigger_type=row.trigger_type,
            temporal_workflow_id=row.temporal_workflow_id,
            status=row.status,
            input=redact(row.input) if row.input is not None else None,
            output=redact(row.output) if row.output is not None else None,
            error=error,
            failure_reason=_failure_reason(error),
            trace_id=row.trace_id,
            created_at=row.created_at,
            started_at=row.started_at,
            finished_at=row.finished_at,
            duration_ms=_duration_ms(row.started_at, row.finished_at),
            usage=usage,
            schedule_id=row.schedule_id,
            scheduled_for=row.scheduled_for,
            webhook_id=row.webhook_id,
            steps=[_step_response(s) for s in steps],
        )


def _duration_ms(started: dt.datetime | None, finished: dt.datetime | None) -> int | None:
    if started is None or finished is None:
        return None
    return round((finished - started).total_seconds() * 1000)


def _failure_reason(error: Mapping[str, Any] | None) -> str | None:
    if not error:
        return None
    message = error.get("message")
    return str(message) if message else str(error.get("type") or "unknown failure")


def _decimal(value: Any) -> Decimal | None:  # noqa: ANN401 - JSON value
    try:
        return None if value is None else Decimal(str(value))
    except InvalidOperation:
        return None


def _count(value: Any) -> int:  # noqa: ANN401 - JSON value
    """A stored usage counter as a whole non-negative number; anything else counts as 0, so one
    malformed row cannot make an execution's views fail."""
    if isinstance(value, bool) or not isinstance(value, int | float | str):
        return 0
    try:
        return max(int(float(value)), 0)
    except (ValueError, OverflowError):
        return 0


def _step_usage(details: Mapping[str, Any] | None) -> UsageSummary | None:
    """Usage recorded by the worker on an agent step; None for steps that made no LLM call."""
    if not details or "prompt_tokens" not in details:
        return None
    prompt = _count(details.get("prompt_tokens"))
    completion = _count(details.get("completion_tokens"))
    cost = _decimal(details.get("estimated_cost_usd"))
    return UsageSummary(
        llm_calls=_count(details.get("llm_calls")),
        prompt_tokens=prompt,
        completion_tokens=completion,
        total_tokens=prompt + completion,
        estimated_cost_usd=None if cost is None else str(cost),
        cost_complete=cost is not None,
    )


def _sum_usage(parts: Sequence[UsageSummary]) -> UsageSummary:
    cost = sum((Decimal(p.estimated_cost_usd) for p in parts if p.estimated_cost_usd), Decimal(0))
    prompt = sum(p.prompt_tokens for p in parts)
    completion = sum(p.completion_tokens for p in parts)
    return UsageSummary(
        llm_calls=sum(p.llm_calls for p in parts),
        prompt_tokens=prompt,
        completion_tokens=completion,
        total_tokens=prompt + completion,
        estimated_cost_usd=str(cost),
        cost_complete=all(p.cost_complete for p in parts),
    )


def _step_response(s: ExecutionStep) -> StepResponse:
    error = redact(s.error) if s.error is not None else None
    details = s.details or {}
    ids = details.get("llm_correlation_ids")
    trace = details.get("trace_id")
    return StepResponse(
        id=s.id,
        node_id=s.node_id,
        attempt=s.attempt,
        status=s.status,
        input=redact(s.input) if s.input is not None else None,
        output=redact(s.output) if s.output is not None else None,
        error=error,
        failure_reason=_failure_reason(error),
        started_at=s.started_at,
        finished_at=s.finished_at,
        duration_ms=_duration_ms(s.started_at, s.finished_at),
        usage=_step_usage(s.details),
        llm_correlation_ids=[str(i) for i in ids] if isinstance(ids, list) else [],
        trace_id=str(trace) if trace else None,
    )


def event_response(e: ExecutionEvent) -> EventResponse:
    """The API view of an event: always redacted, whatever the writer stored."""
    data = redact(e.data, email_bodies=True) if e.data is not None else None
    status = data.get("status") if isinstance(data, dict) else None
    return EventResponse(
        id=e.id,
        seq=e.seq,
        execution_id=e.execution_id,
        node_id=e.node_id,
        attempt=e.attempt,
        kind=e.kind,
        level=e.level,
        message=redact(e.message, email_bodies=True),
        status=status if isinstance(status, str) else None,
        data=data,
        trace_id=e.trace_id,
        created_at=e.created_at,
    )
