"""Postgres adapter of the ``ExecutionStore`` port, using SQLAlchemy Core.

The worker must not import the API's ORM models (import-linter contract), so the tables are
*reflected* from the migrated schema instead of redeclared: the database, owned by the API's
Alembic migrations (ADR-003), stays the single source of truth and a schema mismatch fails at
the first write. All statements are organization-scoped and idempotent.
"""

import uuid
from functools import cached_property
from typing import Any

from sqlalchemy import Connection, Engine, MetaData, Table, func, select, update
from sqlalchemy.dialects.postgresql import insert

from agentflow_execution import TERMINAL_STATUSES, ExecutionStatus
from worker.errors import ExecutionNotFoundError
from worker.store import StepStatus, StoredStep, VersionDefinition
from workflow_validation import IntegrationConnection

_OPEN_STEP = (StepStatus.PENDING.value, StepStatus.RUNNING.value, StepStatus.WAITING_APPROVAL.value)
_OPEN_EXECUTION = tuple(s.value for s in ExecutionStatus if s not in TERMINAL_STATUSES)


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
    def _connections(self) -> Table:
        return self._reflect("integration_connections")

    # --- versions ----------------------------------------------------------------------------

    def load_version(
        self, organization_id: uuid.UUID, workflow_id: uuid.UUID, version_id: uuid.UUID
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
            rows = conn.execute(
                select(c.id, c.provider, c.scopes).where(
                    c.organization_id == organization_id, c.status == "active"
                )
            ).all()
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
        with self._engine.begin() as conn:
            conn.execute(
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
            )
            return self._status(conn, organization_id, execution_id)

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

    # --- steps -------------------------------------------------------------------------------

    def begin_step(
        self,
        organization_id: uuid.UUID,
        execution_id: uuid.UUID,
        node_id: str,
        attempt: int,
        step_input: dict[str, Any],
    ) -> None:
        statement = insert(self._steps).values(
            organization_id=organization_id,
            execution_id=execution_id,
            node_id=node_id,
            attempt=attempt,
            status=StepStatus.RUNNING.value,
            input=step_input,
            started_at=func.now(),
        )
        statement = statement.on_conflict_do_update(
            index_elements=["execution_id", "node_id", "attempt"],
            set_={"status": StepStatus.RUNNING.value, "input": step_input},
            where=self._steps.c.status != StepStatus.COMPLETED.value,
        )
        with self._engine.begin() as conn:
            conn.execute(statement)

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
        with self._engine.begin() as conn:
            conn.execute(
                update(self._steps)
                .where(*self._step_where(organization_id, execution_id, node_id, attempt))
                .values(
                    status=StepStatus.COMPLETED.value,
                    output=output,
                    details=details,
                    finished_at=func.now(),
                    updated_at=func.now(),
                )
            )

    def fail_step(
        self,
        organization_id: uuid.UUID,
        execution_id: uuid.UUID,
        node_id: str,
        attempt: int,
        error: dict[str, Any],
    ) -> None:
        s = self._steps.c
        with self._engine.begin() as conn:
            conn.execute(
                update(self._steps)
                .where(
                    *self._step_where(organization_id, execution_id, node_id, attempt),
                    s.status.in_(_OPEN_STEP),
                )
                .values(
                    status=StepStatus.FAILED.value,
                    error=error,
                    finished_at=func.now(),
                    updated_at=func.now(),
                )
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
        with self._engine.begin() as conn:
            conn.execute(
                update(self._steps)
                .where(*conditions)
                .values(
                    status=status.value,
                    error=error,
                    started_at=func.coalesce(s.started_at, func.now()),
                    finished_at=func.now(),
                    updated_at=func.now(),
                )
            )

    def record_skipped(
        self, organization_id: uuid.UUID, execution_id: uuid.UUID, node_ids: list[str]
    ) -> None:
        if not node_ids:
            return
        rows = [
            {
                "organization_id": organization_id,
                "execution_id": execution_id,
                "node_id": node_id,
                "attempt": 1,
                "status": StepStatus.SKIPPED.value,
            }
            for node_id in node_ids
        ]
        with self._engine.begin() as conn:
            conn.execute(
                insert(self._steps)
                .values(rows)
                .on_conflict_do_nothing(index_elements=["execution_id", "node_id", "attempt"])
            )
