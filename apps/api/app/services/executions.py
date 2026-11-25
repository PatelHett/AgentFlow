import uuid
from typing import Protocol

from sqlalchemy.orm import Session

from agentflow_execution import ErrorType, ExecutionRequest, workflow_id_for
from app.models import WorkflowExecution
from app.models.enums import ExecutionStatus, TriggerType
from app.repositories.scoped import (
    AuditLogRepository,
    ExecutionStepRepository,
    OrgScope,
    WorkflowExecutionRepository,
    WorkflowRepository,
    WorkflowVersionRepository,
)
from app.schemas.executions import ExecutionCreate, ExecutionResponse, StepResponse
from app.services.auth import Clock
from app.services.authorization import Permission, require
from app.services.errors import ConflictError, DispatchError, NotFoundError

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
        self._workflows = WorkflowRepository(session, scope)
        self._versions = WorkflowVersionRepository(session, scope)
        self._audit = AuditLogRepository(session, scope)

    def start(self, body: ExecutionCreate) -> ExecutionResponse:
        require(self._scope, Permission.EXECUTION_RUN)
        workflow = self._workflows.get(body.workflow_id)
        if workflow is None:
            raise NotFoundError("workflow")
        if workflow.archived_at is not None:
            raise ConflictError("archived workflows cannot be run")
        version_id = self._resolve_version(body)
        execution_id = uuid.uuid4()
        row = self._executions.add(
            id=execution_id,
            workflow_id=workflow.id,
            workflow_version_id=version_id,
            trigger_type=TriggerType.MANUAL.value,
            temporal_workflow_id=workflow_id_for(execution_id),
            status=ExecutionStatus.PENDING.value,
            input=body.input,
            created_by_id=self._scope.user_id,
        )
        self._audit.record("execution.started", "workflow_execution", resource_id=row.id)
        self._db.commit()  # the row exists before the workflow does, so workers always find it
        request = ExecutionRequest(
            organization_id=self._scope.organization_id,
            execution_id=execution_id,
            workflow_id=workflow.id,
            workflow_version_id=version_id,
            trigger_type=TriggerType.MANUAL.value,
            trigger_input=body.input,
            timeout_seconds=self._timeout_seconds,
        )
        try:
            self._dispatcher.start(request)
        except Exception as exc:
            row.status = ExecutionStatus.FAILED.value
            row.error = {
                "type": ErrorType.DISPATCH_FAILED.value,
                "message": "the execution engine could not be reached",
            }
            row.started_at = row.finished_at = self._clock()
            self._db.commit()
            raise DispatchError("could not start the execution") from exc
        return self._response(row)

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
        versions = self._versions.list_for_workflow(body.workflow_id)
        if not versions:
            raise ConflictError("workflow has no versions to run")
        return versions[-1].id

    def _load(self, execution_id: uuid.UUID) -> WorkflowExecution:
        row = self._executions.get(execution_id)
        if row is None:
            raise NotFoundError("execution")
        return row

    def _response(self, row: WorkflowExecution, *, with_steps: bool = False) -> ExecutionResponse:
        steps = (
            [
                StepResponse(
                    node_id=s.node_id,
                    attempt=s.attempt,
                    status=s.status,
                    input=s.input,
                    output=s.output,
                    error=s.error,
                    started_at=s.started_at,
                    finished_at=s.finished_at,
                )
                for s in self._steps.list_for_execution(row.id)
            ]
            if with_steps
            else []
        )
        return ExecutionResponse(
            id=row.id,
            workflow_id=row.workflow_id,
            workflow_version_id=row.workflow_version_id,
            trigger_type=row.trigger_type,
            temporal_workflow_id=row.temporal_workflow_id,
            status=row.status,
            input=row.input,
            output=row.output,
            error=row.error,
            created_at=row.created_at,
            started_at=row.started_at,
            finished_at=row.finished_at,
            steps=steps,
        )
