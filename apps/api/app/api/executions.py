import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, status
from sqlalchemy.orm import Session

from app.api.dependencies import (
    get_clock,
    get_db_session,
    get_execution_dispatcher,
    get_org_scope,
    get_settings,
)
from app.core.config import Settings
from app.repositories.scoped import OrgScope
from app.schemas.executions import ExecutionCreate, ExecutionResponse
from app.services.auth import Clock
from app.services.executions import ExecutionDispatcher, ExecutionService

router = APIRouter(prefix="/organizations/{organization_id}/executions", tags=["executions"])

SessionDep = Annotated[Session, Depends(get_db_session)]
ScopeDep = Annotated[OrgScope, Depends(get_org_scope)]
ClockDep = Annotated[Clock, Depends(get_clock)]
SettingsDep = Annotated[Settings, Depends(get_settings)]
DispatcherDep = Annotated[ExecutionDispatcher, Depends(get_execution_dispatcher)]


def _service(
    session: Session,
    scope: OrgScope,
    clock: Clock,
    dispatcher: ExecutionDispatcher,
    settings: Settings,
) -> ExecutionService:
    return ExecutionService(session, scope, clock, dispatcher, settings.execution_timeout_seconds)


@router.post("", response_model=ExecutionResponse, status_code=status.HTTP_201_CREATED)
def start_execution(
    body: ExecutionCreate,
    scope: ScopeDep,
    session: SessionDep,
    clock: ClockDep,
    dispatcher: DispatcherDep,
    settings: SettingsDep,
) -> ExecutionResponse:
    return _service(session, scope, clock, dispatcher, settings).start(body)


@router.get("/{execution_id}", response_model=ExecutionResponse)
def get_execution(
    execution_id: uuid.UUID,
    scope: ScopeDep,
    session: SessionDep,
    clock: ClockDep,
    dispatcher: DispatcherDep,
    settings: SettingsDep,
) -> ExecutionResponse:
    return _service(session, scope, clock, dispatcher, settings).get(execution_id)


@router.post(
    "/{execution_id}/cancel",
    response_model=ExecutionResponse,
    status_code=status.HTTP_202_ACCEPTED,
)
def cancel_execution(
    execution_id: uuid.UUID,
    scope: ScopeDep,
    session: SessionDep,
    clock: ClockDep,
    dispatcher: DispatcherDep,
    settings: SettingsDep,
) -> ExecutionResponse:
    return _service(session, scope, clock, dispatcher, settings).cancel(execution_id)
