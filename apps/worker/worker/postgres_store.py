"""Postgres adapter of the ``ExecutionStore`` port, using SQLAlchemy Core.

The worker must not import the API's ORM models (import-linter contract), so the tables are
*reflected* from the migrated schema instead of redeclared: the database, owned by the API's
Alembic migrations (ADR-003), stays the single source of truth and a schema mismatch fails at
the first write. All statements are organization-scoped and idempotent.
"""

import datetime as dt
import json
import uuid
from functools import cached_property
from typing import Any

from sqlalchemy import (
    Connection,
    Engine,
    MetaData,
    Table,
    func,
    literal_column,
    select,
    text,
    type_coerce,
    update,
)
from sqlalchemy.dialects.postgresql import JSONB, insert

from agentflow_execution import (
    TERMINAL_STATUSES,
    ApprovalStatus,
    ErrorType,
    ExecutionStatus,
    ScheduledRunRequest,
    dst_skipped_execution_id,
    local_time_anomalies,
    new_trace_id,
    previous_run,
    redact,
    redact_text,
    workflow_id_for,
)
from agentflow_execution.quota import execution_refusal
from agentflow_tools.redaction import redact as redact_tool_arguments
from worker.acting_user import acting_user, is_member
from worker.approvals import ApprovalNeeded, ApprovalSettlement, ApprovalTicket
from worker.errors import ExecutionNotFoundError, ScheduleTargetError
from worker.store import (
    OpenExecution,
    RecordedScheduledRun,
    StepStatus,
    StoredStep,
    VersionDefinition,
)
from workflow_validation import IntegrationConnection

_OPEN_STEP = (StepStatus.PENDING.value, StepStatus.RUNNING.value, StepStatus.WAITING_APPROVAL.value)
_OPEN_EXECUTION = tuple(s.value for s in ExecutionStatus if s not in TERMINAL_STATUSES)


_INSERT_AUDIT = text(
    "INSERT INTO audit_logs (organization_id, actor_type, action, resource_type, resource_id, "
    "details) VALUES (:org, 'system', :action, 'approval_request', :resource, "
    "CAST(:details AS jsonb))"
)
# Bounds on the append-only event log (ADR-016): a looping or retrying run cannot grow it without
# limit. A run that reaches the cap gets one final "events truncated" marker and no more events;
# the execution and step rows still carry the full state. Events of finished executions older
# than the retention are removed by ``purge_execution_events``.
MAX_EVENTS_PER_EXECUTION = 1000
MAX_EVENT_DATA_BYTES = 8 * 1024
MAX_EVENT_MESSAGE_CHARS = 1000
DEFAULT_EVENT_RETENTION_DAYS = 30
_STRUCTURE_KEYS = ("branch", "join", "for_each")  # ADR-024 Step details the UI renders
SKIP_REASON_BRANCH = "branch not taken"  # the only skip today; ADR-024 adds more
_USAGE_KEYS = ("llm_calls", "prompt_tokens", "completion_tokens", "estimated_cost_usd")
_INSERT_EVENT = text(
    "INSERT INTO execution_events (organization_id, execution_id, node_id, attempt, kind, level, "
    "message, data, trace_id) "
    "SELECT :org, :execution, :node, :attempt, :kind, :level, :message, CAST(:data AS jsonb), "
    "trace_id FROM workflow_executions WHERE id = :execution AND organization_id = :org "
    "AND (SELECT count(*) FROM execution_events WHERE execution_id = :execution "
    "AND organization_id = :org) < :cap"
)
# Once, when the cap is first hit: the one record that says later events were dropped.
_INSERT_TRUNCATED_MARKER = text(
    "INSERT INTO execution_events (organization_id, execution_id, kind, level, message, data, "
    "trace_id) SELECT :org, :execution, 'log', 'warning', :message, "
    "CAST('{\"truncated\": true}' AS jsonb), trace_id FROM workflow_executions "
    "WHERE id = :execution AND organization_id = :org AND NOT EXISTS (SELECT 1 FROM "
    "execution_events WHERE execution_id = :execution AND organization_id = :org "
    "AND data @> CAST('{\"truncated\": true}' AS jsonb))"
)


_COUNT_KEYS = ("llm_calls", "prompt_tokens", "completion_tokens")


def _clean_usage(details: dict[str, Any] | None) -> dict[str, Any] | None:
    """Usage counters are metered by the API (ADR-017): store only whole non-negative numbers, so a
    malformed value (``"12.5"``, an object, a negative) can never poison the totals."""
    if details is None:
        return None
    cleaned = dict(details)
    for key in _COUNT_KEYS:
        if key not in cleaned:
            continue
        value = cleaned[key]
        if isinstance(value, bool) or not isinstance(value, int | float | str):
            cleaned[key] = 0
            continue
        try:
            number = int(float(value))
        except (ValueError, OverflowError):
            number = 0
        cleaned[key] = max(number, 0) if number < 10**15 else 0
    return cleaned


def _failure(error: dict[str, Any] | None) -> str:
    return str((error or {}).get("message") or "no reason recorded")


class PostgresExecutionStore:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    # Tables are reflected on first use, not at construction: the worker container may start
    # before ``make db-migrate`` has run, and must keep polling (activities retry) until it has.
    def _reflect(self, name: str) -> Table:
        return Table(name, MetaData(), autoload_with=self._engine)

    @cached_property
    def _executions(self) -> Table:
        return self._reflect("workflow_executions")

    @cached_property
    def _steps(self) -> Table:
        return self._reflect("execution_steps")

    @cached_property
    def _versions(self) -> Table:
        return self._reflect("workflow_versions")

    @cached_property
    def _workflows(self) -> Table:
        return self._reflect("workflows")

    @cached_property
    def _connections(self) -> Table:
        return self._reflect("integration_connections")

    # --- versions ----------------------------------------------------------------------------

    def load_version(
        self,
        organization_id: uuid.UUID,
        workflow_id: uuid.UUID,
        version_id: uuid.UUID,
        execution_id: uuid.UUID | None = None,
    ) -> VersionDefinition | None:
        v, c = self._versions.c, self._connections.c
        with self._engine.connect() as conn:
            definition = conn.execute(
                select(v.definition).where(
                    v.id == version_id,
                    v.workflow_id == workflow_id,
                    v.organization_id == organization_id,
                )
            ).scalar_one_or_none()
            if definition is None:
                return None
            # ADR-033: a connection is personal. Validation sees only the ACTING user's own active
            # connections (nobody's when the acting user is unknown), exactly what the resolver
            # will allow at run time.
            acting = (
                acting_user(conn, organization_id, execution_id)
                if execution_id is not None
                else None
            )
            rows = (
                conn.execute(
                    select(c.id, c.provider, c.scopes).where(
                        c.organization_id == organization_id,
                        c.status == "active",
                        c.connected_by_id == acting,
                    )
                ).all()
                if acting is not None and is_member(conn, organization_id, acting)
                else []
            )
        connections = tuple(
            IntegrationConnection(
                id=str(row.id), provider=row.provider, permissions=frozenset(row.scopes or [])
            )
            for row in rows
        )
        return VersionDefinition(definition=definition, connections=connections)

    # --- executions --------------------------------------------------------------------------

    def mark_running(
        self, organization_id: uuid.UUID, execution_id: uuid.UUID, run_id: str
    ) -> ExecutionStatus:
        e = self._executions.c
        with self._engine.begin() as conn:
            before = self._status(conn, organization_id, execution_id)
            conn.execute(
                update(self._executions)
                .where(
                    e.id == execution_id,
                    e.organization_id == organization_id,
                    e.status.in_((ExecutionStatus.PENDING.value, ExecutionStatus.RUNNING.value)),
                )
                .values(
                    status=ExecutionStatus.RUNNING.value,
                    started_at=func.coalesce(e.started_at, func.now()),
                    temporal_run_id=run_id,
                    updated_at=func.now(),
                )
            )
            if before == ExecutionStatus.PENDING:
                self._emit(
                    conn,
                    organization_id,
                    execution_id,
                    "execution.status",
                    "info",
                    "execution started",
                    {"status": ExecutionStatus.RUNNING.value},
                )
            return self._status(conn, organization_id, execution_id)

    def finish_execution(
        self,
        organization_id: uuid.UUID,
        execution_id: uuid.UUID,
        status: ExecutionStatus,
        output: dict[str, Any] | None,
        error: dict[str, Any] | None,
    ) -> ExecutionStatus:
        e = self._executions.c
        error = redact(error) if error is not None else None
        with self._engine.begin() as conn:
            finished = conn.execute(
                update(self._executions)
                .where(
                    e.id == execution_id,
                    e.organization_id == organization_id,
                    e.status.in_(_OPEN_EXECUTION),
                )
                .values(
                    status=status.value,
                    output=output,
                    error=error,
                    started_at=func.coalesce(e.started_at, func.now()),
                    finished_at=func.now(),
                    updated_at=func.now(),
                )
            ).rowcount
            if finished:
                conn.execute(  # ADR-026: Session Memory ends with its Execution
                    text(
                        "DELETE FROM memory_entries WHERE organization_id = :o "
                        "AND execution_id = :e AND scope = 'session'"
                    ),
                    {"o": organization_id, "e": execution_id},
                )
                self._expire_pending_approvals(
                    conn, organization_id, execution_id, f"execution {status.value.lower()}"
                )
                level = {"FAILED": "error", "CANCELLED": "warning"}.get(status.value, "info")
                reason = f": {_failure(error)}" if error else ""
                self._emit(
                    conn,
                    organization_id,
                    execution_id,
                    "execution.status",
                    level,
                    f"execution {status.value.lower()}{reason}",
                    {"status": status.value, **({"error": error} if error else {})},
                )
            return self._status(conn, organization_id, execution_id)

    def list_open_executions(
        self, created_before: dt.datetime, after: uuid.UUID | None, limit: int
    ) -> list[OpenExecution]:
        e = self._executions.c
        query = (
            select(e.organization_id, e.id, e.temporal_workflow_id)
            .where(e.status.in_(_OPEN_EXECUTION), e.created_at < created_before)
            .order_by(e.id)
            .limit(limit)
        )
        if after is not None:
            query = query.where(e.id > after)
        with self._engine.connect() as conn:
            return [OpenExecution(*row) for row in conn.execute(query)]

    def _status(
        self, conn: Connection, organization_id: uuid.UUID, execution_id: uuid.UUID
    ) -> ExecutionStatus:
        e = self._executions.c
        current = conn.execute(
            select(e.status).where(e.id == execution_id, e.organization_id == organization_id)
        ).scalar_one_or_none()
        if current is None:
            raise ExecutionNotFoundError(f"execution {execution_id} not found")
        return ExecutionStatus(current)

    def _emit(
        self,
        conn: Connection,
        organization_id: uuid.UUID,
        execution_id: uuid.UUID,
        kind: str,
        level: str,
        message: str,
        data: dict[str, Any],
        *,
        node_id: str | None = None,
        attempt: int | None = None,
    ) -> None:
        """Append a structured log record in the caller's transaction (so it commits with the
        state change it describes). Everything is redacted before it is written (ADR-016) and
        bounded: oversized data is replaced by a marker, and an execution past the event cap gets
        one final "events truncated" record and no more."""
        # One writer per execution at a time, until its transaction ends: ``seq`` is assigned at
        # insert, so without this a parallel step could commit a lower ``seq`` after a higher one
        # was already visible and a tail by ``seq`` would skip it (ADR-032).
        conn.execute(
            text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
            {"key": f"execution_events:{execution_id}"},
        )
        payload = json.dumps(redact(data, email_bodies=True))
        if len(payload.encode()) > MAX_EVENT_DATA_BYTES:
            kept = {"status": data["status"]} if "status" in data else {}
            payload = json.dumps(
                {**kept, "data_truncated": True, "original_bytes": len(payload.encode())}
            )
        params = {
            "org": organization_id,
            "execution": execution_id,
            "node": node_id,
            "attempt": attempt,
            "kind": kind,
            "level": level,
            "message": redact_text(message)[:MAX_EVENT_MESSAGE_CHARS],
            "data": payload,
            "cap": MAX_EVENTS_PER_EXECUTION,
        }
        if conn.execute(_INSERT_EVENT, params).rowcount == 0:
            conn.execute(
                _INSERT_TRUNCATED_MARKER,
                {
                    **params,
                    "message": f"events truncated: limit of {MAX_EVENTS_PER_EXECUTION} "
                    "events per execution reached; later events are not recorded",
                },
            )

    def purge_execution_events(self, retention_days: int = DEFAULT_EVENT_RETENTION_DAYS) -> int:
        """Delete events older than ``retention_days`` of executions that have finished; returns
        the number removed. Events of running executions are kept however old. The table is
        otherwise append-only: only a transaction that sets the purge flag may delete."""
        with self._engine.begin() as conn:
            conn.execute(text("SET LOCAL agentflow.purge_execution_events = 'on'"))
            return conn.execute(
                text(
                    "DELETE FROM execution_events ev USING workflow_executions we "
                    "WHERE ev.execution_id = we.id AND ev.organization_id = we.organization_id "
                    "AND we.status IN ('COMPLETED', 'FAILED', 'CANCELLED') "
                    "AND ev.created_at < clock_timestamp() - make_interval(days => :days)"
                ),
                {"days": retention_days},
            ).rowcount

    # --- steps -------------------------------------------------------------------------------

    def begin_step(
        self,
        organization_id: uuid.UUID,
        execution_id: uuid.UUID,
        node_id: str,
        attempt: int,
        step_input: dict[str, Any],
        details: dict[str, Any] | None = None,
    ) -> None:
        insert_step = insert(self._steps).values(
            organization_id=organization_id,
            execution_id=execution_id,
            node_id=node_id,
            attempt=attempt,
            status=StepStatus.RUNNING.value,
            input=step_input,
            started_at=func.now(),
            **({"details": redact(details)} if details else {}),
        )
        statement: Any = insert_step.on_conflict_do_update(
            index_elements=["execution_id", "node_id", "attempt"],
            set_={
                "status": StepStatus.RUNNING.value,
                "input": step_input,
                **({"details": redact(details)} if details else {}),
            },
            where=self._steps.c.status != StepStatus.COMPLETED.value,
        ).returning(literal_column("xmax = 0").label("inserted"))
        with self._engine.begin() as conn:
            row = conn.execute(statement).one_or_none()
            if row is not None and row.inserted:
                self._emit(
                    conn,
                    organization_id,
                    execution_id,
                    "step.status",
                    "info",
                    f"step {node_id} started (attempt {attempt})",
                    {"status": StepStatus.RUNNING.value},
                    node_id=node_id,
                    attempt=attempt,
                )

    def _step_where(
        self, organization_id: uuid.UUID, execution_id: uuid.UUID, node_id: str, attempt: int
    ) -> tuple[Any, ...]:
        s = self._steps.c
        return (
            s.organization_id == organization_id,
            s.execution_id == execution_id,
            s.node_id == node_id,
            s.attempt == attempt,
        )

    def complete_step(
        self,
        organization_id: uuid.UUID,
        execution_id: uuid.UUID,
        node_id: str,
        attempt: int,
        output: dict[str, Any],
        details: dict[str, Any] | None,
    ) -> None:
        s = self._steps.c
        details = _clean_usage(redact(details) if details is not None else None)
        with self._engine.begin() as conn:
            done = conn.execute(
                update(self._steps)
                .where(
                    *self._step_where(organization_id, execution_id, node_id, attempt),
                    s.status != StepStatus.COMPLETED.value,
                )
                .values(
                    status=StepStatus.COMPLETED.value,
                    output=output,
                    details=details,
                    finished_at=func.now(),
                    updated_at=func.now(),
                )
            ).rowcount
            if done:
                data: dict[str, Any] = {"status": StepStatus.COMPLETED.value}
                usage = {k: details[k] for k in _USAGE_KEYS if details and k in details}
                if usage:
                    data["usage"] = usage
                for key in _STRUCTURE_KEYS:  # ADR-024: shown live by the Timeline
                    if details and key in details:
                        data[key] = details[key]
                self._emit(
                    conn,
                    organization_id,
                    execution_id,
                    "step.status",
                    "info",
                    f"step {node_id} completed (attempt {attempt})",
                    data,
                    node_id=node_id,
                    attempt=attempt,
                )

    def fail_step(
        self,
        organization_id: uuid.UUID,
        execution_id: uuid.UUID,
        node_id: str,
        attempt: int,
        error: dict[str, Any],
        details: dict[str, Any] | None = None,
    ) -> None:
        s = self._steps.c
        error = redact(error)
        details = _clean_usage(redact(details) if details is not None else None)
        with self._engine.begin() as conn:
            failed = conn.execute(
                update(self._steps)
                .where(
                    *self._step_where(organization_id, execution_id, node_id, attempt),
                    s.status.in_(_OPEN_STEP),
                )
                .values(
                    status=StepStatus.FAILED.value,
                    error=error,
                    **({"details": details} if details is not None else {}),
                    finished_at=func.now(),
                    updated_at=func.now(),
                )
            ).rowcount
            if failed:
                data: dict[str, Any] = {"status": StepStatus.FAILED.value, "error": error}
                usage = {k: details[k] for k in _USAGE_KEYS if details and k in details}
                if usage:
                    data["usage"] = usage
                self._emit(
                    conn,
                    organization_id,
                    execution_id,
                    "step.status",
                    "error",
                    f"step {node_id} failed (attempt {attempt}): {_failure(error)}",
                    data,
                    node_id=node_id,
                    attempt=attempt,
                )

    def completed_step(
        self, organization_id: uuid.UUID, execution_id: uuid.UUID, node_id: str
    ) -> StoredStep | None:
        s = self._steps.c
        with self._engine.connect() as conn:
            row = conn.execute(
                select(s.output, s.details)
                .where(
                    s.organization_id == organization_id,
                    s.execution_id == execution_id,
                    s.node_id == node_id,
                    s.status == StepStatus.COMPLETED.value,
                )
                .order_by(s.attempt.desc())
                .limit(1)
            ).one_or_none()
        if row is None:
            return None
        return StoredStep(output=row.output or {}, details=row.details)

    def close_open_steps(
        self,
        organization_id: uuid.UUID,
        execution_id: uuid.UUID,
        node_id: str | None,
        status: StepStatus,
        error: dict[str, Any] | None,
    ) -> None:
        s = self._steps.c
        conditions = [
            s.organization_id == organization_id,
            s.execution_id == execution_id,
            s.status.in_(_OPEN_STEP),
        ]
        if node_id is not None:
            conditions.append(s.node_id == node_id)
        error = redact(error) if error is not None else None
        with self._engine.begin() as conn:
            closed = conn.execute(
                update(self._steps)
                .where(*conditions)
                .values(
                    status=status.value,
                    error=error,
                    started_at=func.coalesce(s.started_at, func.now()),
                    finished_at=func.now(),
                    updated_at=func.now(),
                )
                .returning(s.node_id, s.attempt)
            ).all()
            level = "warning" if status == StepStatus.CANCELLED else "error"
            for row in closed:
                self._emit(
                    conn,
                    organization_id,
                    execution_id,
                    "step.status",
                    level,
                    f"step {row.node_id} {status.value.lower()} (attempt {row.attempt}): "
                    f"{_failure(error)}",
                    {"status": status.value, **({"error": error} if error else {})},
                    node_id=row.node_id,
                    attempt=row.attempt,
                )

    def checkpoint_evaluation(
        self,
        organization_id: uuid.UUID,
        execution_id: uuid.UUID,
        node_id: str,
        attempt: int,
        evaluation: dict[str, Any],
    ) -> None:
        s = self._steps.c
        value = redact(evaluation)
        with self._engine.begin() as conn:
            conn.execute(
                update(self._steps)
                .where(
                    *self._step_where(organization_id, execution_id, node_id, attempt),
                    s.status.in_(_OPEN_STEP),
                )
                .values(
                    details=func.jsonb_set(
                        func.coalesce(s.details, text("'{}'::jsonb")),
                        text("'{evaluation}'"),
                        type_coerce(value, JSONB),
                    ),
                    updated_at=func.now(),
                )
            )

    def recorded_evaluation(
        self, organization_id: uuid.UUID, execution_id: uuid.UUID, node_id: str
    ) -> dict[str, Any] | None:
        s = self._steps.c
        with self._engine.connect() as conn:
            row = conn.execute(
                select(s.details)
                .where(
                    s.organization_id == organization_id,
                    s.execution_id == execution_id,
                    s.node_id == node_id,
                    s.status != StepStatus.COMPLETED.value,
                    s.details.has_key("evaluation"),
                )
                .order_by(s.attempt.desc())
                .limit(1)
            ).one_or_none()
        found = row.details.get("evaluation") if row is not None else None
        return found if isinstance(found, dict) else None

    def record_skipped(
        self,
        organization_id: uuid.UUID,
        execution_id: uuid.UUID,
        node_ids: list[str],
        reasons: dict[str, str] | None = None,
        structures: dict[str, dict[str, Any]] | None = None,
    ) -> None:
        if not node_ids:
            return
        reasons = reasons or {}
        rows = [
            {
                "organization_id": organization_id,
                "execution_id": execution_id,
                "node_id": node_id,
                "attempt": 1,
                "status": StepStatus.SKIPPED.value,
                "details": {
                    "skip_reason": reasons.get(node_id, SKIP_REASON_BRANCH),
                    **((structures or {}).get(node_id) or {}),
                },
            }
            for node_id in node_ids
        ]
        with self._engine.begin() as conn:
            inserted = conn.execute(
                insert(self._steps)
                .values(rows)
                .on_conflict_do_nothing(index_elements=["execution_id", "node_id", "attempt"])
                .returning(self._steps.c.node_id)
            ).all()
            for row in inserted:
                reason = reasons.get(row.node_id, SKIP_REASON_BRANCH)
                self._emit(
                    conn,
                    organization_id,
                    execution_id,
                    "step.status",
                    "info",
                    f"step {row.node_id} skipped",
                    {"status": StepStatus.SKIPPED.value, "skip_reason": reason},
                    node_id=row.node_id,
                    attempt=1,
                )

    def step_id(
        self, organization_id: uuid.UUID, execution_id: uuid.UUID, node_id: str
    ) -> uuid.UUID | None:
        """The id of the latest Step row of a node (a body Step's ``parent_step_id``)."""
        s = self._steps.c
        with self._engine.connect() as conn:
            found = conn.execute(
                select(s.id)
                .where(
                    s.organization_id == organization_id,
                    s.execution_id == execution_id,
                    s.node_id == node_id,
                )
                .order_by(s.attempt.desc())
                .limit(1)
            ).scalar_one_or_none()
        return found

    def load_item(
        self, organization_id: uuid.UUID, execution_id: uuid.UUID, node_id: str, index: int
    ) -> Any:  # noqa: ANN401
        """Element ``index`` of the list a For-Each Step stored in its input (ADR-024): the
        element is read here, never carried through workflow history."""
        s = self._steps.c
        with self._engine.connect() as conn:
            row = conn.execute(
                select(s.input)
                .where(
                    s.organization_id == organization_id,
                    s.execution_id == execution_id,
                    s.node_id == node_id,
                )
                .order_by(s.attempt.desc())
                .limit(1)
            ).one_or_none()
        items = (row.input or {}).get("items") if row is not None else None
        if not isinstance(items, list) or not 0 <= index < len(items):
            raise KeyError(f"no item {index} stored for step {node_id!r}")
        return items[index]

    # --- approvals (ADR-014) -----------------------------------------------------------------

    def wait_step(
        self, organization_id: uuid.UUID, execution_id: uuid.UUID, node_id: str, attempt: int
    ) -> None:
        s = self._steps.c
        with self._engine.begin() as conn:
            moved = conn.execute(
                update(self._steps)
                .where(
                    *self._step_where(organization_id, execution_id, node_id, attempt),
                    s.status == StepStatus.RUNNING.value,
                )
                .values(status=StepStatus.WAITING_APPROVAL.value, updated_at=func.now())
            ).rowcount
            if moved:
                self._emit(
                    conn,
                    organization_id,
                    execution_id,
                    "step.status",
                    "info",
                    f"step {node_id} waiting for approval (attempt {attempt})",
                    {"status": StepStatus.WAITING_APPROVAL.value},
                    node_id=node_id,
                    attempt=attempt,
                )

    def _audit(
        self,
        conn: Connection,
        organization_id: uuid.UUID,
        request_id: uuid.UUID,
        action: str,
        details: dict[str, Any],
    ) -> None:
        conn.execute(
            _INSERT_AUDIT,
            {
                "org": organization_id,
                "action": action,
                "resource": request_id,
                "details": json.dumps(redact(details, email_bodies=True)),
            },
        )

    def create_approval_request(
        self,
        organization_id: uuid.UUID,
        execution_id: uuid.UUID,
        node_id: str,
        needed: ApprovalNeeded,
        ttl_seconds: int,
    ) -> ApprovalTicket:
        # The approver must see what the grant binds: the arguments are stored COMPLETE (credentials
        # redacted, nothing truncated, bodies kept) together with their digest and size.
        action: dict[str, Any] = redact(
            {"kind": needed.kind, "prompt": needed.prompt, "tool": needed.tool},
            email_bodies=True,
        )
        action["arguments"] = (
            None
            if needed.arguments is None
            else redact_tool_arguments(needed.arguments, complete=True)
        )
        action["arguments_digest"] = needed.arguments_digest
        action["arguments_size_bytes"] = needed.arguments_size_bytes
        if needed.delegation_chain:  # ADR-025: the approver sees which Agent asks, and via whom
            action["delegation_chain"] = redact(needed.delegation_chain, email_bodies=True)
        params: dict[str, Any] = {
            "org": organization_id,
            "execution": execution_id,
            "node": node_id,
            "action": json.dumps(action),
            "context": json.dumps(redact(needed.context, email_bodies=True)),
            "tool": needed.tool,
            "digest": needed.arguments_digest,
            "ttl": float(ttl_seconds),
        }
        with self._engine.begin() as conn:
            self._status(conn, organization_id, execution_id)  # not found -> typed error
            existing = conn.execute(
                text(
                    "SELECT id, EXTRACT(EPOCH FROM (expires_at - clock_timestamp())) AS left "
                    "FROM approval_requests WHERE execution_id = :execution AND node_id = :node "
                    "AND organization_id = :org AND status = 'pending'"
                ),
                params,
            ).one_or_none()
            if existing is not None:  # the activity was delivered twice
                return ApprovalTicket(
                    request_id=existing.id, expires_in_seconds=max(float(existing.left), 0.0)
                )
            request_id = conn.execute(
                text(
                    "INSERT INTO approval_requests (organization_id, execution_id, node_id, "
                    "requested_action, context, expires_at, tool_name, arguments_digest, "
                    "requested_by_id) "
                    "SELECT :org, :execution, :node, CAST(:action AS jsonb), "
                    "CAST(:context AS jsonb), clock_timestamp() + make_interval(secs => :ttl), "
                    ":tool, :digest, created_by_id FROM workflow_executions "
                    "WHERE id = :execution AND organization_id = :org RETURNING id"
                ),
                params,
            ).scalar_one()
            e = self._executions.c
            moved = conn.execute(
                update(self._executions)
                .where(
                    e.id == execution_id,
                    e.organization_id == organization_id,
                    e.status.in_((ExecutionStatus.PENDING.value, ExecutionStatus.RUNNING.value)),
                )
                .values(status=ExecutionStatus.WAITING_APPROVAL.value, updated_at=func.now())
            ).rowcount
            if moved:
                self._emit(
                    conn,
                    organization_id,
                    execution_id,
                    "execution.status",
                    "info",
                    f"execution waiting for approval at {node_id}",
                    {
                        "status": ExecutionStatus.WAITING_APPROVAL.value,
                        "approval_request_id": str(request_id),
                    },
                    node_id=node_id,
                )
            self._audit(
                conn,
                organization_id,
                request_id,
                "approval.requested",
                {
                    "execution_id": str(execution_id),
                    "node_id": node_id,
                    "kind": needed.kind,
                    "tool": needed.tool,
                    "arguments_digest": needed.arguments_digest,
                    "arguments_size_bytes": needed.arguments_size_bytes,
                },
            )
        return ApprovalTicket(request_id=request_id, expires_in_seconds=float(ttl_seconds))

    def _expire_pending_approvals(
        self,
        conn: Connection,
        organization_id: uuid.UUID,
        execution_id: uuid.UUID,
        reason: str,
        request_id: uuid.UUID | None = None,
    ) -> None:
        """Pending -> expired (nobody can decide it any more), audited. Idempotent."""
        rows = conn.execute(
            text(
                "UPDATE approval_requests SET status = 'expired', decided_at = clock_timestamp(), "
                "decision_comment = :reason WHERE organization_id = :org "
                "AND execution_id = :execution AND status = 'pending' "
                "AND (CAST(:rid AS uuid) IS NULL OR id = CAST(:rid AS uuid)) RETURNING id, node_id"
            ),
            {
                "org": organization_id,
                "execution": execution_id,
                "reason": reason,
                "rid": request_id,
            },
        ).all()
        for row in rows:
            self._audit(
                conn,
                organization_id,
                row.id,
                "approval.expired",
                {"execution_id": str(execution_id), "node_id": row.node_id, "reason": reason},
            )

    def settle_approval(
        self,
        organization_id: uuid.UUID,
        execution_id: uuid.UUID,
        request_id: uuid.UUID,
        *,
        expire: bool,
    ) -> ApprovalSettlement:
        with self._engine.begin() as conn:
            if expire:
                self._expire_pending_approvals(
                    conn, organization_id, execution_id, "no decision before it expired", request_id
                )
            row = conn.execute(
                text(
                    "SELECT status, decided_by_id, decision_comment FROM approval_requests "
                    "WHERE id = :id AND organization_id = :org AND execution_id = :execution"
                ),
                {"id": request_id, "org": organization_id, "execution": execution_id},
            ).one_or_none()
            if row is None:
                raise ExecutionNotFoundError(f"approval request {request_id} not found")
            status = ApprovalStatus(row.status)
            if status is ApprovalStatus.APPROVED:
                e = self._executions.c
                resumed = conn.execute(
                    update(self._executions)
                    .where(
                        e.id == execution_id,
                        e.organization_id == organization_id,
                        e.status == ExecutionStatus.WAITING_APPROVAL.value,
                    )
                    .values(status=ExecutionStatus.RUNNING.value, updated_at=func.now())
                ).rowcount
                if resumed:
                    self._emit(
                        conn,
                        organization_id,
                        execution_id,
                        "execution.status",
                        "info",
                        "execution resumed after approval",
                        {
                            "status": ExecutionStatus.RUNNING.value,
                            "approval_request_id": str(request_id),
                        },
                    )
        return ApprovalSettlement(
            status=status, decided_by_id=row.decided_by_id, comment=row.decision_comment
        )

    # --- scheduled fires (ADR-015) -----------------------------------------------------------

    def _exists(self, conn: Connection, org: uuid.UUID, execution_id: uuid.UUID) -> bool:
        e = self._executions.c
        return (
            conn.execute(select(e.id).where(e.id == execution_id, e.organization_id == org)).first()
            is not None
        )

    def _record_dst_skips(
        self,
        conn: Connection,
        request: ScheduledRunRequest,
        scheduled_for: dt.datetime,
        version_id: uuid.UUID,
        now: dt.datetime,
    ) -> None:
        """Temporal never fires a local time that daylight saving removed, so nothing would say
        the run was skipped. The next fire looks back to the previous real occurrence and records
        each gap time in between as a CANCELLED ``DstSkipped`` row (once: the id is derived), so
        it shows up in the schedule's history. Gaps from before the schedule existed are ignored.
        """
        previous = previous_run(request.cron, request.timezone, before=scheduled_for)
        if previous is None:
            return
        created = conn.execute(
            text(
                "SELECT created_at FROM workflow_schedules "
                "WHERE id = :id AND organization_id = :org"
            ),
            {"id": request.schedule_id, "org": request.organization_id},
        ).scalar_one_or_none()
        for gap in local_time_anomalies(
            request.cron, request.timezone, after=previous, until=scheduled_for
        ):
            if gap.kind != "skipped" or (created is not None and gap.instant <= created):
                continue
            skipped_id = dst_skipped_execution_id(request.schedule_id, gap.instant)
            conn.execute(
                insert(self._executions)
                .values(
                    id=skipped_id,
                    organization_id=request.organization_id,
                    workflow_id=request.workflow_id,
                    workflow_version_id=version_id,
                    trigger_type="schedule",
                    temporal_workflow_id=workflow_id_for(skipped_id),
                    input=request.trigger_input,
                    schedule_id=request.schedule_id,
                    scheduled_for=gap.instant,
                    status=ExecutionStatus.CANCELLED.value,
                    error={
                        "type": ErrorType.DST_SKIPPED.value,
                        "message": (
                            f"{gap.local:%Y-%m-%d %H:%M} does not exist in {request.timezone} "
                            "(the clocks moved forward); the run was skipped"
                        ),
                    },
                    started_at=now,
                    finished_at=now,
                    trace_id=new_trace_id(),
                )
                .on_conflict_do_nothing()
            )

    def record_scheduled_execution(
        self,
        request: ScheduledRunRequest,
        execution_id: uuid.UUID,
        scheduled_for: dt.datetime,
        now: dt.datetime,
        dropped: dict[str, Any] | None,
        trace_id: str | None = None,
    ) -> RecordedScheduledRun:
        w, v, e = self._workflows.c, self._versions.c, self._executions.c
        org = request.organization_id
        with self._engine.begin() as conn:
            archived = conn.execute(
                select(w.archived_at, w.id).where(
                    w.id == request.workflow_id, w.organization_id == org
                )
            ).one_or_none()
            if archived is None:
                raise ScheduleTargetError(f"workflow {request.workflow_id} not found")
            version_query = select(v.id).where(
                v.workflow_id == request.workflow_id, v.organization_id == org
            )
            if request.version_id is not None:
                version_query = version_query.where(v.id == request.version_id)
            version_id = conn.execute(
                version_query.order_by(v.version_number.desc()).limit(1)
            ).scalar_one_or_none()
            if version_id is None:
                raise ScheduleTargetError("the schedule's workflow version was not found")
            if archived.archived_at is not None and dropped is None:
                dropped = {
                    "type": ErrorType.WORKFLOW_ARCHIVED.value,
                    "message": "the scheduled workflow is archived",
                }
            if dropped is None and not self._exists(conn, org, execution_id):
                # The same admission the API applies to manual runs (ADR-017). The subscription
                # row stays locked until this transaction commits the row below, so concurrent
                # fires cannot overshoot the plan. A retry finds its row and is not re-admitted.
                refusal = execution_refusal(conn, org, dt.datetime.now(dt.UTC))
                if refusal is not None:
                    dropped = {
                        "type": ErrorType.QUOTA_EXCEEDED.value,
                        "message": refusal.message,
                        "resource": refusal.resource,
                        "limit": refusal.limit,
                        "used": refusal.used,
                        "plan": refusal.plan,
                    }
            values: dict[str, Any] = {
                "id": execution_id,
                "organization_id": org,
                "workflow_id": request.workflow_id,
                "workflow_version_id": version_id,
                "trigger_type": "schedule",
                "temporal_workflow_id": workflow_id_for(execution_id),
                "input": request.trigger_input,
                "schedule_id": request.schedule_id,
                "scheduled_for": scheduled_for,
                "status": ExecutionStatus.PENDING.value,
                "trace_id": trace_id,
            }
            if dropped is not None:
                values.update(
                    status=ExecutionStatus.CANCELLED.value,
                    error=dropped,
                    started_at=now,
                    finished_at=now,
                )
            conn.execute(insert(self._executions).values(**values).on_conflict_do_nothing())
            self._record_dst_skips(conn, request, scheduled_for, version_id, now)
            row = conn.execute(
                select(e.status, e.workflow_version_id, e.trace_id).where(
                    e.id == execution_id, e.organization_id == org
                )
            ).one()
        return RecordedScheduledRun(
            execution_id, row.workflow_version_id, ExecutionStatus(row.status), row.trace_id
        )
