from typing import Annotated

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.api.dependencies import get_clock, get_db_session, get_principal
from app.schemas.organizations import InvitationAccept, InvitationAccepted
from app.services.auth import Clock, Principal
from app.services.invitations import InvitationAcceptanceService

router = APIRouter(prefix="/invitations", tags=["invitations"])


@router.post("/accept", response_model=InvitationAccepted)
def accept_invitation(
    body: InvitationAccept,
    principal: Annotated[Principal, Depends(get_principal)],
    session: Annotated[Session, Depends(get_db_session)],
    clock: Annotated[Clock, Depends(get_clock)],
) -> InvitationAccepted:
    return InvitationAcceptanceService(session, clock).accept(principal, body.token)
