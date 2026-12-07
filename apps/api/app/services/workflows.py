import uuid
from typing import Any

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models import Workflow
from app.repositories.scoped import (
    AuditLogRepository,
    OrgScope,
    ProjectRepository,
    WorkflowRepository,
)
from app.schemas.workflows import (
    ProjectCreate,
    ProjectResponse,
    WorkflowCreate,
    WorkflowResponse,
    WorkflowUpdate,
)
from app.services.auth import Clock
from app.services.authorization import Permission, require
from app.services.errors import ConflictError, NotFoundError


class WorkflowService:
    """Projects and workflows of one organization. Authorization is enforced here, not in HTTP."""

    def __init__(self, session: Session, scope: OrgScope, clock: Clock) -> None:
        self._db = session
        self._scope = scope
        self._clock = clock
        self._projects = ProjectRepository(session, scope)
        self._workflows = WorkflowRepository(session, scope)
        self._audit = AuditLogRepository(session, scope)

    def list_projects(self) -> list[ProjectResponse]:
        require(self._scope, Permission.WORKFLOW_READ)
        return [
            ProjectResponse(id=p.id, name=p.name, description=p.description)
            for p in self._projects.list()
        ]

    def create_project(self, body: ProjectCreate) -> ProjectResponse:
        require(self._scope, Permission.WORKFLOW_WRITE)
        project = self._projects.add(name=body.name, description=body.description)
        self._audit.record("project.created", "project", resource_id=project.id)
        self._db.commit()
        return ProjectResponse(id=project.id, name=project.name, description=project.description)

    def list_workflows(self, *, include_archived: bool = False) -> list[WorkflowResponse]:
        """Live workflows; deleted (archived) ones only when asked for."""
        require(self._scope, Permission.WORKFLOW_READ)
        return [
            _workflow(w)
            for w in self._workflows.list()
            if include_archived or w.archived_at is None
        ]

    def get_workflow(self, workflow_id: uuid.UUID) -> WorkflowResponse:
        require(self._scope, Permission.WORKFLOW_READ)
        row = self._workflows.get(workflow_id)
        if row is None:
            raise NotFoundError("workflow")
        return _workflow(row)

    def create_workflow(self, body: WorkflowCreate) -> WorkflowResponse:
        require(self._scope, Permission.WORKFLOW_WRITE)
        if self._projects.get(body.project_id) is None:
            raise NotFoundError("project")
        try:
            row = self._workflows.add(
                project_id=body.project_id,
                name=body.name,
                description=body.description,
                created_by_id=self._scope.user_id,
            )
        except IntegrityError as exc:
            self._db.rollback()
            raise ConflictError(_NAME_TAKEN) from exc
        self._audit.record("workflow.created", "workflow", resource_id=row.id)
        self._db.commit()
        return _workflow(row)

    def update_workflow(self, workflow_id: uuid.UUID, body: WorkflowUpdate) -> WorkflowResponse:
        require(self._scope, Permission.WORKFLOW_WRITE)
        changes: dict[str, Any] = body.model_dump(exclude_unset=True, exclude={"archived"})
        if body.archived is not None:
            changes["archived_at"] = self._clock() if body.archived else None
        try:
            row = self._workflows.update(workflow_id, **changes)
        except IntegrityError as exc:  # a rename, or a restore, onto a live workflow's name
            self._db.rollback()
            raise ConflictError(_NAME_TAKEN) from exc
        if row is None:
            raise NotFoundError("workflow")
        self._audit.record("workflow.updated", "workflow", resource_id=row.id)
        self._db.commit()
        return _workflow(row)

    def delete_workflow(self, workflow_id: uuid.UUID) -> None:
        """Delete = archive: hidden from the list, never run again (manual, schedule or webhook
        runs all refuse an archived workflow), while past Executions, approvals and the audit
        trail keep pointing at its immutable versions. Restore with PATCH ``archived: false``."""
        require(self._scope, Permission.WORKFLOW_WRITE)
        row = self._workflows.get(workflow_id)
        if row is None:
            raise NotFoundError("workflow")
        if row.archived_at is None:
            self._workflows.update(workflow_id, archived_at=self._clock())
        self._audit.record("workflow.deleted", "workflow", resource_id=row.id)
        self._db.commit()


_NAME_TAKEN = "a workflow with this name already exists in the project"


def _workflow(row: Workflow) -> WorkflowResponse:
    return WorkflowResponse(
        id=row.id,
        project_id=row.project_id,
        name=row.name,
        description=row.description,
        archived_at=row.archived_at,
    )
