"""The worker's persistence port (ADR-003 tables ``workflow_executions`` / ``execution_steps``).

Only activities call it; workflow code never touches it. Every method is idempotent so a
duplicate activity delivery or a retry after a lost result cannot corrupt state, and every
method is scoped by organization. Adapters: ``PostgresExecutionStore`` (production, SQLAlchemy
Core against the migrated schema) and an in-memory double in the tests.
"""

import datetime as dt
import uuid
from dataclasses import dataclass
from enum import StrEnum
from typing import Any, Protocol

from agentflow_execution import ExecutionStatus, ScheduledRunRequest
from workflow_validation import IntegrationConnection


class StepStatus(StrEnum):
    """Mirrors the database CHECK constraint on execution_steps.status."""

    PENDING = "PENDING"
    RUNNING = "RUNNING"
    WAITING_APPROVAL = "WAITING_APPROVAL"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"
    SKIPPED = "SKIPPED"
    CANCELLED = "CANCELLED"


@dataclass(frozen=True)
class VersionDefinition:
    """An immutable workflow version plus the organization's usable integration connections."""

    definition: dict[str, Any]
    connections: tuple[IntegrationConnection, ...] = ()


@dataclass(frozen=True)
class StoredStep:
    output: dict[str, Any]
    details: dict[str, Any] | None


@dataclass(frozen=True)
class RecordedScheduledRun:
    execution_id: uuid.UUID
    workflow_version_id: uuid.UUID
    status: ExecutionStatus


class ScheduleStore(Protocol):
    """Persistence of scheduled fires (ADR-015): one ``workflow_executions`` row per fire."""

    def record_scheduled_execution(
        self,
        request: ScheduledRunRequest,
        execution_id: uuid.UUID,
        scheduled_for: dt.datetime,
        now: dt.datetime,
        dropped: dict[str, Any] | None,
    ) -> RecordedScheduledRun:
        """Insert the row of a scheduled fire, PENDING, or CANCELLED with ``dropped`` as its error
        when the run is not going to execute. Idempotent: the same ``execution_id`` again returns
        the existing row. Raises ``ScheduleTargetError`` if the workflow or version is gone."""
        ...


class ExecutionStore(Protocol):
    def load_version(
        self, organization_id: uuid.UUID, workflow_id: uuid.UUID, version_id: uuid.UUID
    ) -> VersionDefinition | None: ...

    def mark_running(
        self, organization_id: uuid.UUID, execution_id: uuid.UUID, run_id: str
    ) -> ExecutionStatus:
        """PENDING/RUNNING -> RUNNING (sets started_at once). Returns the resulting status."""
        ...

    def finish_execution(
        self,
        organization_id: uuid.UUID,
        execution_id: uuid.UUID,
        status: ExecutionStatus,
        output: dict[str, Any] | None,
        error: dict[str, Any] | None,
    ) -> ExecutionStatus:
        """Move a non-terminal execution to a terminal status; the first terminal status wins."""
        ...

    def begin_step(
        self,
        organization_id: uuid.UUID,
        execution_id: uuid.UUID,
        node_id: str,
        attempt: int,
        step_input: dict[str, Any],
    ) -> None: ...

    def complete_step(
        self,
        organization_id: uuid.UUID,
        execution_id: uuid.UUID,
        node_id: str,
        attempt: int,
        output: dict[str, Any],
        details: dict[str, Any] | None,
    ) -> None: ...

    def fail_step(
        self,
        organization_id: uuid.UUID,
        execution_id: uuid.UUID,
        node_id: str,
        attempt: int,
        error: dict[str, Any],
    ) -> None: ...

    def completed_step(
        self, organization_id: uuid.UUID, execution_id: uuid.UUID, node_id: str
    ) -> StoredStep | None:
        """The stored result of a node that already completed, so it is never run twice."""
        ...

    def close_open_steps(
        self,
        organization_id: uuid.UUID,
        execution_id: uuid.UUID,
        node_id: str | None,
        status: StepStatus,
        error: dict[str, Any] | None,
    ) -> None:
        """Move PENDING/RUNNING steps (of one node, or all) to ``status``: for attempts that
        ended without reporting back (timeout, cancellation, worker crash)."""
        ...

    def record_skipped(
        self, organization_id: uuid.UUID, execution_id: uuid.UUID, node_ids: list[str]
    ) -> None: ...


class WorkerStore(ExecutionStore, ScheduleStore, Protocol):
    """Everything the worker persists: executions and scheduled fires."""
