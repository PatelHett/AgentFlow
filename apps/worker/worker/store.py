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
from worker.approvals import ApprovalNeeded, ApprovalSettlement, ApprovalTicket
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
    """An immutable workflow version plus the integration connections its acting user may use."""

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
    trace_id: str | None = None


@dataclass(frozen=True)
class OpenExecution:
    """A non-terminal execution row, as far as reconciliation needs to know it."""

    organization_id: uuid.UUID
    execution_id: uuid.UUID
    temporal_workflow_id: str


class ReconcileStore(Protocol):
    def list_open_executions(
        self, created_before: dt.datetime, after: uuid.UUID | None, limit: int
    ) -> list[OpenExecution]:
        """PENDING/RUNNING/WAITING_APPROVAL executions created before ``created_before``, ordered
        by id, strictly after ``after`` (keyset paging), at most ``limit``."""
        ...


class ScheduleStore(Protocol):
    """Persistence of scheduled fires (ADR-015): one ``workflow_executions`` row per fire."""

    def record_scheduled_execution(
        self,
        request: ScheduledRunRequest,
        execution_id: uuid.UUID,
        scheduled_for: dt.datetime,
        now: dt.datetime,
        dropped: dict[str, Any] | None,
        trace_id: str | None = None,
    ) -> RecordedScheduledRun:
        """Insert the row of a scheduled fire, PENDING, or CANCELLED with ``dropped`` as its error
        when the run is not going to execute. Idempotent: the same ``execution_id`` again returns
        the existing row (and its trace id). Raises ``ScheduleTargetError`` if the workflow or
        version is gone."""
        ...


class ExecutionStore(Protocol):
    def load_version(
        self,
        organization_id: uuid.UUID,
        workflow_id: uuid.UUID,
        version_id: uuid.UUID,
        execution_id: uuid.UUID | None = None,
    ) -> VersionDefinition | None:
        """The version plus the connections the execution's acting user may use (ADR-033)."""
        ...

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
        details: dict[str, Any] | None = None,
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
        details: dict[str, Any] | None = None,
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
        self,
        organization_id: uuid.UUID,
        execution_id: uuid.UUID,
        node_ids: list[str],
        reasons: dict[str, str] | None = None,
        structures: dict[str, dict[str, Any]] | None = None,
    ) -> None: ...

    def step_id(
        self, organization_id: uuid.UUID, execution_id: uuid.UUID, node_id: str
    ) -> uuid.UUID | None:
        """The id of a node's latest Step row (ADR-024: ``parent_step_id`` of its body Steps)."""
        ...

    def load_item(
        self, organization_id: uuid.UUID, execution_id: uuid.UUID, node_id: str, index: int
    ) -> Any:  # noqa: ANN401
        """Element ``index`` of the list a For-Each Step stored in its input (ADR-024)."""
        ...


class ApprovalStore(Protocol):
    """Persistence of human approval requests (ADR-014) in ``approval_requests``."""

    def wait_step(
        self, organization_id: uuid.UUID, execution_id: uuid.UUID, node_id: str, attempt: int
    ) -> None:
        """RUNNING -> WAITING_APPROVAL for a step that is paused for a person."""
        ...

    def create_approval_request(
        self,
        organization_id: uuid.UUID,
        execution_id: uuid.UUID,
        node_id: str,
        needed: ApprovalNeeded,
        ttl_seconds: int,
    ) -> ApprovalTicket:
        """Record the request and move the execution to WAITING_APPROVAL (event, audit entry),
        all in one transaction. Idempotent: a pending request of the same node is returned."""
        ...

    def settle_approval(
        self,
        organization_id: uuid.UUID,
        execution_id: uuid.UUID,
        request_id: uuid.UUID,
        *,
        expire: bool,
    ) -> ApprovalSettlement:
        """The request's current status. With ``expire`` a still-pending request becomes
        ``expired`` (the expiry timer fired). A decided request resumes the execution (back to
        RUNNING) when it was approved. The database is the only source of truth for decisions."""
        ...


class AttemptStore(Protocol):
    """ADR-027: the attempts of an Evaluator loop, checkpointed in the Step row's ``details``."""

    def checkpoint_evaluation(
        self,
        organization_id: uuid.UUID,
        execution_id: uuid.UUID,
        node_id: str,
        attempt: int,
        evaluation: dict[str, Any],
    ) -> None:
        """Write ``details.evaluation`` of the open Step row ``attempt`` (a Temporal retry)."""
        ...

    def recorded_evaluation(
        self, organization_id: uuid.UUID, execution_id: uuid.UUID, node_id: str
    ) -> dict[str, Any] | None:
        """``details.evaluation`` of the latest not-completed row of the node, or None."""
        ...


class WorkerStore(
    ExecutionStore, ScheduleStore, ApprovalStore, ReconcileStore, AttemptStore, Protocol
):
    """Everything the worker persists: executions, scheduled fires and approval requests."""
