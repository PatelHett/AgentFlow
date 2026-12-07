import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import User, WorkflowVersion
from app.repositories.scoped import (
    AuditLogRepository,
    OrgScope,
    WorkflowRepository,
    WorkflowVersionRepository,
)
from app.schemas.workflows import (
    ValidateRequest,
    VersionCreate,
    VersionResponse,
    VersionSummary,
)
from app.services.authorization import Permission, require
from app.services.errors import NotFoundError
from app.services.tools import ToolService
from workflow_schema import ValidationReport
from workflow_validation import validate


class WorkflowVersionService:
    """Immutable versions of a workflow, and validation of a candidate definition.

    Saving and publishing are the same operation: a new immutable version. The editor (ADR-006)
    saves drafts that may still fail validation, so structural conformance to the ADR-005 schema
    is enforced here (422) while semantic findings are reported by `validate` (ADR-007).
    """

    def __init__(self, session: Session, scope: OrgScope) -> None:
        self._db = session
        self._scope = scope
        self._workflows = WorkflowRepository(session, scope)
        self._versions = WorkflowVersionRepository(session, scope)
        self._audit = AuditLogRepository(session, scope)

    def _require_workflow(self, workflow_id: uuid.UUID) -> None:
        if self._workflows.get(workflow_id) is None:
            raise NotFoundError("workflow")

    def create(self, workflow_id: uuid.UUID, body: VersionCreate) -> VersionResponse:
        require(self._scope, Permission.WORKFLOW_WRITE)
        self._require_workflow(workflow_id)
        definition = body.definition.model_dump(mode="json")
        row = self._versions.create_next(workflow_id, definition)
        self._audit.record(
            "workflow.version_created",
            "workflow_version",
            resource_id=row.id,
            details={"workflow_id": str(workflow_id), "version_number": row.version_number},
        )
        self._db.commit()
        return _full(row)

    def list(self, workflow_id: uuid.UUID) -> list[VersionSummary]:
        require(self._scope, Permission.WORKFLOW_READ)
        self._require_workflow(workflow_id)
        rows = self._versions.list_for_workflow(workflow_id)
        authors = {r.created_by_id for r in rows if r.created_by_id is not None}
        names = (
            dict(
                self._db.execute(select(User.id, User.display_name).where(User.id.in_(authors)))
                .tuples()
                .all()
            )
            if authors
            else {}
        )
        return [
            _summary(v).model_copy(update={"created_by_name": names.get(v.created_by_id)})
            if v.created_by_id is not None
            else _summary(v)
            for v in rows
        ]

    def latest(self, workflow_id: uuid.UUID) -> VersionResponse:
        require(self._scope, Permission.WORKFLOW_READ)
        self._require_workflow(workflow_id)
        row = self._versions.latest_for_workflow(workflow_id)
        if row is None:
            raise NotFoundError("workflow version")
        return _full(row)

    def get(self, workflow_id: uuid.UUID, version_number: int) -> VersionResponse:
        require(self._scope, Permission.WORKFLOW_READ)
        self._require_workflow(workflow_id)
        row = self._versions.get_by_number(workflow_id, version_number)
        if row is None:
            raise NotFoundError("workflow version")
        return _full(row)

    def validate(self, workflow_id: uuid.UUID, body: ValidateRequest) -> ValidationReport:
        """Runs the ADR-007 engine with the organization's tools, grants and connections."""
        require(self._scope, Permission.WORKFLOW_READ)
        self._require_workflow(workflow_id)
        context = ToolService(self._db, self._scope).validation_context(body.definition)
        return validate(body.definition, context)


def _summary(row: WorkflowVersion) -> VersionSummary:
    return VersionSummary(
        id=row.id,
        workflow_id=row.workflow_id,
        version_number=row.version_number,
        created_at=row.created_at,
        created_by_id=row.created_by_id,
    )


def _full(row: WorkflowVersion) -> VersionResponse:
    return VersionResponse(**_summary(row).model_dump(), definition=row.definition)
