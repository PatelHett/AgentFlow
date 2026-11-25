"""Organization-scoped repositories.

Every query is filtered by the organization of an `OrgScope`, and new rows always take their
organization from the scope. A scope can only be obtained through
`IdentityRepository.open_scope`, which verifies membership, so an organization id supplied by a
client is never trusted on its own.
"""

import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any, ClassVar

from sqlalchemy import Select, func, select
from sqlalchemy.orm import InstrumentedAttribute, Session

from app.models import (
    AgentDefinition,
    ApprovalRequest,
    AuditLog,
    Base,
    ExecutionStep,
    IntegrationConnection,
    OrganizationToolGrant,
    Project,
    Workflow,
    WorkflowExecution,
    WorkflowVersion,
)
from app.models.enums import ActorType, Role

PROTECTED_FIELDS = frozenset({"id", "organization_id"})


@dataclass(frozen=True)
class OrgScope:
    """The organization a request is allowed to act on, and who is acting."""

    organization_id: uuid.UUID
    user_id: uuid.UUID
    role: Role


class AppendOnlyRepository[M: Base]:
    """Read and insert access to one entity type within one organization."""

    model: type[M]

    def __init__(self, session: Session, scope: OrgScope) -> None:
        self.session = session
        self.scope = scope

    def _column(self, name: str) -> InstrumentedAttribute[Any]:
        column: InstrumentedAttribute[Any] = getattr(self.model, name)
        return column

    def _scoped(self) -> Select[tuple[M]]:
        return select(self.model).where(
            self._column("organization_id") == self.scope.organization_id
        )

    def _ordering(self) -> Sequence[Any]:  # noqa: ANN401 - column or ordering expressions
        return (self._column("created_at"), self._column("id"))

    def get(self, row_id: uuid.UUID) -> M | None:
        return self.session.scalars(
            self._scoped().where(self._column("id") == row_id)
        ).one_or_none()

    def list(self, *, limit: int = 100, offset: int = 0) -> Sequence[M]:
        query = self._scoped().order_by(*self._ordering()).limit(limit).offset(offset)
        return self.session.scalars(query).all()

    def add(self, **fields: Any) -> M:  # noqa: ANN401 - column values are heterogeneous
        if "organization_id" in fields:
            raise ValueError("organization_id is taken from the scope and cannot be supplied")
        row = self.model(organization_id=self.scope.organization_id, **fields)
        self.session.add(row)
        self.session.flush()
        return row


class ScopedRepository[M: Base](AppendOnlyRepository[M]):
    """Adds update and delete for entities that are allowed to change."""

    def update(self, row_id: uuid.UUID, **changes: Any) -> M | None:  # noqa: ANN401
        forbidden = PROTECTED_FIELDS & changes.keys()
        if forbidden:
            raise ValueError(f"cannot change {', '.join(sorted(forbidden))}")
        row = self.get(row_id)
        if row is None:
            return None
        for name, value in changes.items():
            setattr(row, name, value)
        self.session.flush()
        return row

    def delete(self, row_id: uuid.UUID) -> bool:
        row = self.get(row_id)
        if row is None:
            return False
        self.session.delete(row)
        self.session.flush()
        return True


class ProjectRepository(ScopedRepository[Project]):
    model = Project


class WorkflowRepository(ScopedRepository[Workflow]):
    model = Workflow


class AgentDefinitionRepository(ScopedRepository[AgentDefinition]):
    model = AgentDefinition


class IntegrationConnectionRepository(ScopedRepository[IntegrationConnection]):
    model = IntegrationConnection

    def find_account(self, provider: str, external_account_id: str) -> IntegrationConnection | None:
        return self.session.scalars(
            self._scoped().where(
                IntegrationConnection.provider == provider,
                IntegrationConnection.external_account_id == external_account_id,
            )
        ).one_or_none()


class WorkflowExecutionRepository(ScopedRepository[WorkflowExecution]):
    model = WorkflowExecution


class ExecutionStepRepository(ScopedRepository[ExecutionStep]):
    model = ExecutionStep

    def list_for_execution(self, execution_id: uuid.UUID) -> Sequence[ExecutionStep]:
        query = (
            self._scoped()
            .where(ExecutionStep.execution_id == execution_id)
            .order_by(ExecutionStep.created_at, ExecutionStep.node_id, ExecutionStep.attempt)
        )
        return self.session.scalars(query).all()


class ApprovalRequestRepository(ScopedRepository[ApprovalRequest]):
    model = ApprovalRequest


class WorkflowVersionRepository(AppendOnlyRepository[WorkflowVersion]):
    """Versions are immutable snapshots: this repository can only add and read them."""

    model = WorkflowVersion

    def create_next(self, workflow_id: uuid.UUID, definition: dict[str, Any]) -> WorkflowVersion:
        # Lock the workflow row so concurrent writers get distinct, sequential numbers.
        locked = self.session.scalars(
            select(Workflow)
            .where(
                Workflow.id == workflow_id,
                Workflow.organization_id == self.scope.organization_id,
            )
            .with_for_update()
        ).one_or_none()
        if locked is None:
            raise LookupError(f"workflow {workflow_id} not found in this organization")
        latest = self.session.scalar(
            select(func.coalesce(func.max(WorkflowVersion.version_number), 0)).where(
                WorkflowVersion.workflow_id == workflow_id
            )
        )
        return self.add(
            workflow_id=workflow_id,
            version_number=(latest or 0) + 1,
            definition=definition,
            created_by_id=self.scope.user_id,
        )

    def get_by_number(self, workflow_id: uuid.UUID, version_number: int) -> WorkflowVersion | None:
        return self.session.scalars(
            self._scoped().where(
                WorkflowVersion.workflow_id == workflow_id,
                WorkflowVersion.version_number == version_number,
            )
        ).one_or_none()

    def latest_for_workflow(self, workflow_id: uuid.UUID) -> WorkflowVersion | None:
        query = (
            self._scoped()
            .where(WorkflowVersion.workflow_id == workflow_id)
            .order_by(WorkflowVersion.version_number.desc())
            .limit(1)
        )
        return self.session.scalars(query).one_or_none()

    def list_for_workflow(self, workflow_id: uuid.UUID) -> Sequence[WorkflowVersion]:
        query = (
            self._scoped()
            .where(WorkflowVersion.workflow_id == workflow_id)
            .order_by(WorkflowVersion.version_number)
        )
        return self.session.scalars(query).all()


class ToolGrantRepository(ScopedRepository[OrganizationToolGrant]):
    """Which registered tools this organization has enabled (ADR-012)."""

    model = OrganizationToolGrant

    def names(self) -> frozenset[str]:
        rows = self.session.scalars(self._scoped()).all()
        return frozenset(row.tool_name for row in rows)

    def find(self, tool_name: str) -> OrganizationToolGrant | None:
        return self.session.scalars(
            self._scoped().where(OrganizationToolGrant.tool_name == tool_name)
        ).one_or_none()


class AuditLogRepository(AppendOnlyRepository[AuditLog]):
    """Append-only audit trail, listed newest first."""

    model = AuditLog

    ACTOR: ClassVar[str] = ActorType.USER.value

    def _ordering(self) -> Sequence[Any]:  # noqa: ANN401 - column or ordering expressions
        return (self._column("created_at").desc(), self._column("id").desc())

    def record(
        self,
        action: str,
        resource_type: str,
        *,
        resource_id: uuid.UUID | None = None,
        details: dict[str, Any] | None = None,
    ) -> AuditLog:
        return self.add(
            actor_user_id=self.scope.user_id,
            actor_type=self.ACTOR,
            action=action,
            resource_type=resource_type,
            resource_id=resource_id,
            details=details,
        )
