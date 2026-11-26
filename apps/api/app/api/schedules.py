import uuid
from dataclasses import asdict
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Response, status
from sqlalchemy.orm import Session

from app.api.dependencies import (
    get_clock,
    get_db_session,
    get_execution_dispatcher,
    get_org_scope,
    get_schedule_backend,
    get_settings,
)
from app.core.config import Settings
from app.repositories.scoped import OrgScope
from app.schemas.executions import ExecutionResponse
from app.schemas.schedules import (
    DriftItem,
    PreviewRequest,
    PreviewResponse,
    ReconcileResponse,
    ScheduleCreate,
    ScheduleResponse,
    ScheduleUpdate,
)
from app.services.auth import Clock
from app.services.executions import ExecutionDispatcher, ExecutionService
from app.services.schedules import ScheduleBackend, ScheduleService

router = APIRouter(prefix="/organizations/{organization_id}/schedules", tags=["schedules"])


def get_schedule_service(
    scope: Annotated[OrgScope, Depends(get_org_scope)],
    session: Annotated[Session, Depends(get_db_session)],
    clock: Annotated[Clock, Depends(get_clock)],
    backend: Annotated[ScheduleBackend, Depends(get_schedule_backend)],
    dispatcher: Annotated[ExecutionDispatcher, Depends(get_execution_dispatcher)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> ScheduleService:
    timeout = settings.execution_timeout_seconds
    executions = ExecutionService(session, scope, clock, dispatcher, timeout)
    return ScheduleService(
        session, scope, clock, backend, executions, timeout, settings.schedule_late_grace_seconds
    )


ServiceDep = Annotated[ScheduleService, Depends(get_schedule_service)]


@router.post("", response_model=ScheduleResponse, status_code=status.HTTP_201_CREATED)
def create_schedule(body: ScheduleCreate, service: ServiceDep) -> ScheduleResponse:
    return service.create(body)


@router.get("", response_model=list[ScheduleResponse])
def list_schedules(
    service: ServiceDep, workflow_id: uuid.UUID | None = None
) -> list[ScheduleResponse]:
    return service.list_schedules(workflow_id)


@router.post("/preview", response_model=PreviewResponse)
def preview_candidate(body: PreviewRequest, service: ServiceDep) -> PreviewResponse:
    """The next runs of a cron expression and timezone, without creating anything."""
    return service.preview_candidate(body)


@router.post("/reconcile", response_model=ReconcileResponse)
def reconcile_schedules(service: ServiceDep, repair: bool = True) -> ReconcileResponse:
    """Find (and by default repair) drift between the database and Temporal's schedules."""
    return ReconcileResponse(
        drift=[DriftItem(**asdict(d)) for d in service.reconcile(repair=repair)]
    )


@router.get("/{schedule_id}", response_model=ScheduleResponse)
def get_schedule(schedule_id: uuid.UUID, service: ServiceDep) -> ScheduleResponse:
    return service.get(schedule_id)


@router.patch("/{schedule_id}", response_model=ScheduleResponse)
def update_schedule(
    schedule_id: uuid.UUID, body: ScheduleUpdate, service: ServiceDep
) -> ScheduleResponse:
    return service.update(schedule_id, body)


@router.post("/{schedule_id}/enable", response_model=ScheduleResponse)
def enable_schedule(schedule_id: uuid.UUID, service: ServiceDep) -> ScheduleResponse:
    return service.enable(schedule_id)


@router.post("/{schedule_id}/disable", response_model=ScheduleResponse)
def disable_schedule(schedule_id: uuid.UUID, service: ServiceDep) -> ScheduleResponse:
    return service.disable(schedule_id)


@router.delete("/{schedule_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_schedule(schedule_id: uuid.UUID, service: ServiceDep) -> Response:
    service.delete(schedule_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/{schedule_id}/preview", response_model=PreviewResponse)
def preview_schedule(
    schedule_id: uuid.UUID, service: ServiceDep, count: Annotated[int, Query(ge=1, le=50)] = 5
) -> PreviewResponse:
    return service.preview(schedule_id, count)


@router.post(
    "/{schedule_id}/run", response_model=ExecutionResponse, status_code=status.HTTP_201_CREATED
)
def run_schedule_now(schedule_id: uuid.UUID, service: ServiceDep) -> ExecutionResponse:
    return service.run_now(schedule_id)


@router.get("/{schedule_id}/executions", response_model=list[ExecutionResponse])
def schedule_history(
    schedule_id: uuid.UUID,
    service: ServiceDep,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> list[ExecutionResponse]:
    return service.history(schedule_id, limit=limit, offset=offset)
