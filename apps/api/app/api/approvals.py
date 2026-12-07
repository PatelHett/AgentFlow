import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.api.dependencies import (
    get_approval_signaler,
    get_clock,
    get_db_session,
    get_org_scope,
)
from app.repositories.scoped import OrgScope
from app.schemas.approvals import (
    ApprovalPage,
    ApprovalResponse,
    ApprovalSettingsResponse,
    ApprovalSettingsUpdate,
    DecisionBody,
)
from app.services.approvals import ApprovalService, ApprovalSignaler
from app.services.auth import Clock

router = APIRouter(prefix="/organizations/{organization_id}/approvals", tags=["approvals"])

SessionDep = Annotated[Session, Depends(get_db_session)]
ScopeDep = Annotated[OrgScope, Depends(get_org_scope)]
ClockDep = Annotated[Clock, Depends(get_clock)]
SignalerDep = Annotated[ApprovalSignaler, Depends(get_approval_signaler)]


def _service(
    session: Session, scope: OrgScope, clock: Clock, signaler: ApprovalSignaler
) -> ApprovalService:
    return ApprovalService(session, scope, clock, signaler)


@router.get("", response_model=ApprovalPage)
def list_approvals(
    scope: ScopeDep,
    session: SessionDep,
    clock: ClockDep,
    signaler: SignalerDep,
    status: Annotated[
        str | None, Query(pattern="^(pending|approved|rejected|expired|decided|all)$")
    ] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    cursor: Annotated[str | None, Query()] = None,
) -> ApprovalPage:
    return _service(session, scope, clock, signaler).list(status=status, limit=limit, cursor=cursor)


# declared before "/{request_id}" so "settings" is not read as a request id
@router.get("/settings", response_model=ApprovalSettingsResponse)
def get_settings(
    scope: ScopeDep, session: SessionDep, clock: ClockDep, signaler: SignalerDep
) -> ApprovalSettingsResponse:
    return _service(session, scope, clock, signaler).settings()


@router.put("/settings", response_model=ApprovalSettingsResponse)
def update_settings(
    body: ApprovalSettingsUpdate,
    scope: ScopeDep,
    session: SessionDep,
    clock: ClockDep,
    signaler: SignalerDep,
) -> ApprovalSettingsResponse:
    return _service(session, scope, clock, signaler).update_settings(body)


@router.get("/{request_id}", response_model=ApprovalResponse)
def get_approval(
    request_id: uuid.UUID,
    scope: ScopeDep,
    session: SessionDep,
    clock: ClockDep,
    signaler: SignalerDep,
) -> ApprovalResponse:
    return _service(session, scope, clock, signaler).get(request_id)


@router.post("/{request_id}/approve", response_model=ApprovalResponse)
def approve(
    request_id: uuid.UUID,
    scope: ScopeDep,
    session: SessionDep,
    clock: ClockDep,
    signaler: SignalerDep,
    body: DecisionBody | None = None,
) -> ApprovalResponse:
    return _service(session, scope, clock, signaler).approve(
        request_id, body.comment if body else None
    )


@router.post("/{request_id}/reject", response_model=ApprovalResponse)
def reject(
    request_id: uuid.UUID,
    scope: ScopeDep,
    session: SessionDep,
    clock: ClockDep,
    signaler: SignalerDep,
    body: DecisionBody | None = None,
) -> ApprovalResponse:
    return _service(session, scope, clock, signaler).reject(
        request_id, body.comment if body else None
    )
