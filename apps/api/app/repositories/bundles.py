"""Import records (ADR-030) and organization Templates (ADR-029), scoped to one organization."""

import uuid
from collections.abc import Sequence

from sqlalchemy import func, select, text

from app.models import AgentDefinition, Workflow, WorkflowImport, WorkflowTemplate
from app.repositories.scoped import AppendOnlyRepository, ScopedRepository


class WorkflowImportRepository(ScopedRepository[WorkflowImport]):
    model = WorkflowImport

    def get_for_update(self, import_id: uuid.UUID) -> WorkflowImport | None:
        return self.session.scalars(
            self._scoped().where(WorkflowImport.id == import_id).with_for_update()
        ).one_or_none()

    def count_last_hour(self) -> int:
        return (
            self.session.scalar(
                select(func.count())
                .select_from(WorkflowImport)
                .where(
                    WorkflowImport.organization_id == self.scope.organization_id,
                    WorkflowImport.created_at > func.clock_timestamp() - text("interval '1 hour'"),
                )
            )
            or 0
        )

    def seconds_until_slot(self) -> int:
        """Seconds until the oldest import of the last hour leaves the window."""
        value = self.session.scalar(
            select(
                func.extract(
                    "epoch",
                    func.min(WorkflowImport.created_at)
                    + text("interval '1 hour'")
                    - func.clock_timestamp(),
                )
            ).where(
                WorkflowImport.organization_id == self.scope.organization_id,
                WorkflowImport.created_at > func.clock_timestamp() - text("interval '1 hour'"),
            )
        )
        return max(1, int(value or 1))


class WorkflowNameRepository(AppendOnlyRepository[Workflow]):
    """Names in use, so a new Workflow or Agent can be given a unique one."""

    model = Workflow

    def workflow_names(self, project_id: uuid.UUID) -> set[str]:
        return set(
            self.session.scalars(
                select(Workflow.name).where(
                    Workflow.organization_id == self.scope.organization_id,
                    Workflow.project_id == project_id,
                )
            )
        )

    def agent_names(self) -> set[str]:
        return set(
            self.session.scalars(
                select(AgentDefinition.name).where(
                    AgentDefinition.organization_id == self.scope.organization_id
                )
            )
        )


class WorkflowTemplateRepository(ScopedRepository[WorkflowTemplate]):
    model = WorkflowTemplate

    def page(self, *, published_only: bool, limit: int, offset: int) -> Sequence[WorkflowTemplate]:
        query = self._scoped()
        if published_only:
            query = query.where(WorkflowTemplate.published_at.is_not(None))
        query = query.order_by(WorkflowTemplate.name, WorkflowTemplate.id)
        return self.session.scalars(query.limit(limit).offset(offset)).all()

    def count(self) -> int:
        return (
            self.session.scalar(
                select(func.count())
                .select_from(WorkflowTemplate)
                .where(WorkflowTemplate.organization_id == self.scope.organization_id)
            )
            or 0
        )

    def clones_last_hour(self) -> int:
        """Workflows of this organization created from a Template in the last hour."""
        return (
            self.session.scalar(
                select(func.count())
                .select_from(Workflow)
                .where(
                    Workflow.organization_id == self.scope.organization_id,
                    Workflow.origin["kind"].astext == "template",
                    Workflow.created_at > func.clock_timestamp() - text("interval '1 hour'"),
                )
            )
            or 0
        )

    def find_by_name(self, name: str) -> WorkflowTemplate | None:
        return self.session.scalars(self._scoped().where(WorkflowTemplate.name == name)).first()
