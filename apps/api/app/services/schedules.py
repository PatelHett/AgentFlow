"""Workflow schedules (ADR-015): the row is the record, a Temporal Schedule does the firing.

The API is only a Temporal *client*. Every change is written to the database inside a savepoint,
then mirrored into Temporal, and committed only if Temporal accepted it, so the two cannot
disagree about whether a schedule exists. Cron arithmetic (preview) is the shared, deterministic
``agentflow_execution.next_runs``; the same function decides what a late run does in the worker.
"""

import datetime as dt
import uuid
from typing import Protocol

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from agentflow_execution import (
    InvalidScheduleError,
    MissedPolicy,
    ScheduleDefinition,
    ScheduleExistsError,
    local_time_anomalies,
    next_runs,
)
from app.models import WorkflowSchedule
from app.repositories.scoped import (
    AuditLogRepository,
    IntegrationConnectionRepository,
    OrgScope,
    WorkflowRepository,
    WorkflowScheduleRepository,
    WorkflowVersionRepository,
)
from app.schemas.executions import ExecutionResponse
from app.schemas.schedules import (
    PreviewRequest,
    PreviewResponse,
    ScheduleCreate,
    ScheduleResponse,
    ScheduleUpdate,
)
from app.services.auth import Clock
from app.services.authorization import Permission, require
from app.services.errors import ConflictError, DispatchError, NotFoundError, UnprocessableError
from app.services.executions import ExecutionService
from workflow_validation import IntegrationConnection, ValidationContext, validate


class ScheduleBackend(Protocol):
    """How the API talks to Temporal Schedules. Only ever a client."""

    def create(self, definition: ScheduleDefinition) -> None:
        """Raises ScheduleExistsError if Temporal already has a schedule with this id."""
        ...

    def update(self, definition: ScheduleDefinition) -> None: ...

    def set_paused(self, temporal_schedule_id: str, *, paused: bool) -> None: ...

    def delete(self, temporal_schedule_id: str) -> None:
        """Idempotent."""
        ...


class ScheduleService:
    def __init__(
        self,
        session: Session,
        scope: OrgScope,
        clock: Clock,
        backend: ScheduleBackend,
        executions: ExecutionService,
        timeout_seconds: int,
        late_grace_seconds: int,
    ) -> None:
        self._db = session
        self._scope = scope
        self._clock = clock
        self._backend = backend
        self._executions = executions
        self._timeout_seconds = timeout_seconds
        self._late_grace_seconds = late_grace_seconds
        self._schedules = WorkflowScheduleRepository(session, scope)
        self._workflows = WorkflowRepository(session, scope)
        self._versions = WorkflowVersionRepository(session, scope)
        self._connections = IntegrationConnectionRepository(session, scope)
        self._audit = AuditLogRepository(session, scope)

    # --- queries -----------------------------------------------------------------------------

    def list_schedules(self, workflow_id: uuid.UUID | None) -> list[ScheduleResponse]:
        require(self._scope, Permission.SCHEDULE_READ)
        return [self._response(row) for row in self._schedules.list_for_workflow(workflow_id)]

    def get(self, schedule_id: uuid.UUID) -> ScheduleResponse:
        require(self._scope, Permission.SCHEDULE_READ)
        return self._response(self._load(schedule_id))

    def preview(self, schedule_id: uuid.UUID, count: int) -> PreviewResponse:
        require(self._scope, Permission.SCHEDULE_READ)
        row = self._load(schedule_id)
        return self._preview_response(row.cron, row.timezone, count)

    def preview_candidate(self, body: PreviewRequest) -> PreviewResponse:
        require(self._scope, Permission.SCHEDULE_READ)
        return self._preview_response(body.cron, body.timezone, body.count)

    def history(
        self, schedule_id: uuid.UUID, *, limit: int, offset: int
    ) -> list[ExecutionResponse]:
        require(self._scope, Permission.EXECUTION_READ)
        self._load(schedule_id)
        return self._executions.history(schedule_id, limit=limit, offset=offset)

    # --- commands ----------------------------------------------------------------------------

    def create(self, body: ScheduleCreate) -> ScheduleResponse:
        require(self._scope, Permission.SCHEDULE_WRITE)
        workflow = self._workflows.get(body.workflow_id)
        if workflow is None:
            raise NotFoundError("workflow")
        if workflow.archived_at is not None:
            raise ConflictError("archived workflows cannot be scheduled")
        self._next_runs(body.cron, body.timezone, 1)  # rejects a bad cron, timezone, never-fires
        self._require_runnable_version(workflow.id, body.version_id)
        if self._schedules.find(workflow.id, body.name) is not None:
            raise ConflictError("this workflow already has a schedule with that name")
        schedule_id = uuid.uuid4()
        definition = ScheduleDefinition(
            organization_id=self._scope.organization_id,
            workflow_id=workflow.id,
            schedule_id=schedule_id,
            name=body.name,
            cron=body.cron,
            timezone=body.timezone,
            enabled=body.enabled,
            missed_policy=MissedPolicy(body.missed_policy.value),
            catchup_window_seconds=body.catchup_window_seconds,
            version_id=body.version_id,
            trigger_input=body.input,
            late_grace_seconds=self._late_grace_seconds,
            timeout_seconds=self._timeout_seconds,
        )
        try:
            with self._db.begin_nested():
                row = self._schedules.add(
                    id=schedule_id,
                    workflow_id=workflow.id,
                    workflow_version_id=body.version_id,
                    name=body.name,
                    cron=body.cron,
                    timezone=body.timezone,
                    enabled=body.enabled,
                    missed_policy=body.missed_policy.value,
                    catchup_window_seconds=body.catchup_window_seconds,
                    input=body.input,
                    temporal_schedule_id=definition.temporal_schedule_id,
                    created_by_id=self._scope.user_id,
                )
                self._audit.record("schedule.created", "workflow_schedule", resource_id=row.id)
                self._mirror_create(definition)
        except IntegrityError as exc:  # a concurrent create won the unique index
            raise ConflictError("this workflow already has a schedule with that name") from exc
        self._commit_or_undo(definition)
        return self._response(row)

    def update(self, schedule_id: uuid.UUID, body: ScheduleUpdate) -> ScheduleResponse:
        require(self._scope, Permission.SCHEDULE_WRITE)
        row = self._load(schedule_id)
        sent = body.model_fields_set
        changes: dict[str, object] = {}
        for name in ("cron", "timezone", "catchup_window_seconds", "input"):
            if name in sent and getattr(body, name) is not None:
                changes[name] = getattr(body, name)
        if "missed_policy" in sent and body.missed_policy is not None:
            changes["missed_policy"] = body.missed_policy.value
        if "version_id" in sent:
            changes["workflow_version_id"] = body.version_id
        cron = str(changes.get("cron", row.cron))
        timezone = str(changes.get("timezone", row.timezone))
        self._next_runs(cron, timezone, 1)
        if "version_id" in sent:
            self._require_runnable_version(row.workflow_id, body.version_id)
        with self._db.begin_nested():
            for name, value in changes.items():
                setattr(row, name, value)
            self._db.flush()
            self._audit.record("schedule.updated", "workflow_schedule", resource_id=row.id)
            self._mirror(lambda: self._backend.update(self._definition(row)))
        self._db.commit()
        self._db.refresh(row)
        return self._response(row)

    def enable(self, schedule_id: uuid.UUID) -> ScheduleResponse:
        require(self._scope, Permission.SCHEDULE_WRITE)
        row = self._load(schedule_id)
        workflow = self._workflows.get(row.workflow_id)
        if workflow is None or workflow.archived_at is not None:
            raise ConflictError("archived workflows cannot be scheduled")
        self._require_runnable_version(row.workflow_id, row.workflow_version_id)
        return self._set_enabled(row, enabled=True)

    def disable(self, schedule_id: uuid.UUID) -> ScheduleResponse:
        require(self._scope, Permission.SCHEDULE_WRITE)
        return self._set_enabled(self._load(schedule_id), enabled=False)

    def delete(self, schedule_id: uuid.UUID) -> None:
        require(self._scope, Permission.SCHEDULE_WRITE)
        row = self._load(schedule_id)
        with self._db.begin_nested():
            row.deleted_at = self._clock()
            self._db.flush()
            self._audit.record("schedule.deleted", "workflow_schedule", resource_id=row.id)
            self._mirror(lambda: self._backend.delete(row.temporal_schedule_id))
        self._db.commit()

    def run_now(self, schedule_id: uuid.UUID) -> ExecutionResponse:
        require(self._scope, Permission.EXECUTION_RUN)
        return self._executions.run_schedule_now(self._load(schedule_id))

    # --- helpers -----------------------------------------------------------------------------

    def _set_enabled(self, row: WorkflowSchedule, *, enabled: bool) -> ScheduleResponse:
        with self._db.begin_nested():
            row.enabled = enabled
            self._db.flush()
            action = "schedule.enabled" if enabled else "schedule.disabled"
            self._audit.record(action, "workflow_schedule", resource_id=row.id)
            self._mirror(
                lambda: self._backend.set_paused(row.temporal_schedule_id, paused=not enabled)
            )
        self._db.commit()
        self._db.refresh(row)
        return self._response(row)

    def _mirror(self, call: "_Call") -> None:
        try:
            call()
        except Exception as exc:
            raise DispatchError("could not reach the schedule engine") from exc

    def _mirror_create(self, definition: ScheduleDefinition) -> None:
        try:
            try:
                self._backend.create(definition)
            except ScheduleExistsError:
                # Temporal has a schedule for this id but the database has none (a create that
                # died half way): take it over instead of failing forever.
                self._backend.update(definition)
        except Exception as exc:
            raise DispatchError("could not reach the schedule engine") from exc

    def _commit_or_undo(self, definition: ScheduleDefinition) -> None:
        try:
            self._db.commit()
        except Exception:
            try:
                self._backend.delete(definition.temporal_schedule_id)
            finally:
                self._db.rollback()
            raise

    def _definition(self, row: WorkflowSchedule) -> ScheduleDefinition:
        return ScheduleDefinition(
            organization_id=row.organization_id,
            workflow_id=row.workflow_id,
            schedule_id=row.id,
            name=row.name,
            cron=row.cron,
            timezone=row.timezone,
            enabled=row.enabled,
            missed_policy=MissedPolicy(row.missed_policy),
            catchup_window_seconds=row.catchup_window_seconds,
            version_id=row.workflow_version_id,
            trigger_input=row.input,
            late_grace_seconds=self._late_grace_seconds,
            timeout_seconds=self._timeout_seconds,
        )

    def _load(self, schedule_id: uuid.UUID) -> WorkflowSchedule:
        row = self._schedules.get(schedule_id)
        if row is None:
            raise NotFoundError("schedule")
        return row

    def _preview_response(self, cron: str, timezone: str, count: int) -> PreviewResponse:
        runs = self._next_runs(cron, timezone, count)
        notes = [
            (
                f"{a.local:%Y-%m-%d %H:%M} does not exist in {timezone} (the clocks move forward): "
                "the run is skipped that day and recorded as skipped in the history"
                if a.kind == "skipped"
                else f"{a.local:%Y-%m-%d %H:%M} happens twice in {timezone} (the clocks move "
                "back): the schedule fires at both instants"
            )
            for a in local_time_anomalies(cron, timezone, after=self._clock(), until=runs[-1])
        ]
        return PreviewResponse(cron=cron, timezone=timezone, next_runs=runs, notes=notes)

    def _next_runs(self, cron: str, timezone: str, count: int) -> list[dt.datetime]:
        try:
            return next_runs(cron, timezone, after=self._clock(), count=count)
        except InvalidScheduleError as exc:
            raise UnprocessableError(str(exc)) from exc

    def _require_runnable_version(
        self, workflow_id: uuid.UUID, version_id: uuid.UUID | None
    ) -> None:
        """The version a schedule would run (pinned or latest) must pass validation (ADR-007)."""
        if version_id is not None:
            version = self._versions.get(version_id)
            if version is None or version.workflow_id != workflow_id:
                raise NotFoundError("workflow version")
        else:
            version = self._versions.latest_for_workflow(workflow_id)
            if version is None:
                raise ConflictError("workflow has no versions to schedule")
        connections = tuple(
            IntegrationConnection(
                id=str(c.id), provider=c.provider, permissions=frozenset(c.scopes or [])
            )
            for c in self._connections.list(limit=1000)
            if c.status == "active"
        )
        report = validate(version.definition, ValidationContext(connections=connections))
        if not report.valid:
            codes = sorted({i.code.value for i in report.issues if i.severity.value == "error"})
            raise UnprocessableError(f"the workflow version failed validation: {', '.join(codes)}")

    def _response(self, row: WorkflowSchedule) -> ScheduleResponse:
        try:
            upcoming = next_runs(row.cron, row.timezone, after=self._clock(), count=1)
        except InvalidScheduleError:
            upcoming = []
        return ScheduleResponse(
            id=row.id,
            workflow_id=row.workflow_id,
            workflow_version_id=row.workflow_version_id,
            name=row.name,
            cron=row.cron,
            timezone=row.timezone,
            enabled=row.enabled,
            missed_policy=row.missed_policy,
            catchup_window_seconds=row.catchup_window_seconds,
            input=row.input,
            next_run_at=upcoming[0] if upcoming else None,
            created_at=row.created_at,
            updated_at=row.updated_at,
        )


class _Call(Protocol):
    def __call__(self) -> None: ...
