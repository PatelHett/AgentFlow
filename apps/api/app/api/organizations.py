import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Response, status
from sqlalchemy.orm import Session

from app.api.dependencies import (
    get_clock,
    get_db_session,
    get_org_scope,
    get_principal,
    get_settings,
)
from app.core.config import Settings
from app.models.enums import Role
from app.repositories.scoped import OrgScope
from app.schemas.organizations import (
    InvitationCreate,
    InvitationCreated,
    InvitationResponse,
    MemberResponse,
    OrganizationCreate,
    OrganizationResponse,
    RoleChange,
)
from app.schemas.workflows import (
    ProjectCreate,
    ProjectResponse,
    WorkflowCreate,
    WorkflowResponse,
    WorkflowUpdate,
)
from app.services.auth import Clock, Principal
from app.services.invitations import InvitationService
from app.services.organizations import MembershipService, OrganizationService
from app.services.workflows import WorkflowService

router = APIRouter(prefix="/organizations", tags=["organizations"])

SessionDep = Annotated[Session, Depends(get_db_session)]
PrincipalDep = Annotated[Principal, Depends(get_principal)]
# The scope is derived from the authenticated principal plus a membership check (never trusted
# from the client); see get_org_scope.
ScopeDep = Annotated[OrgScope, Depends(get_org_scope)]
ClockDep = Annotated[Clock, Depends(get_clock)]
SettingsDep = Annotated[Settings, Depends(get_settings)]


@router.post("", response_model=OrganizationResponse, status_code=status.HTTP_201_CREATED)
def create_organization(
    body: OrganizationCreate, principal: PrincipalDep, session: SessionDep
) -> OrganizationResponse:
    return OrganizationService(session).create(principal, body)


@router.get("", response_model=list[OrganizationResponse])
def list_organizations(principal: PrincipalDep, session: SessionDep) -> list[OrganizationResponse]:
    return OrganizationService(session).list_for(principal)


@router.get("/{organization_id}/projects", response_model=list[ProjectResponse])
def list_projects(scope: ScopeDep, session: SessionDep, clock: ClockDep) -> list[ProjectResponse]:
    return WorkflowService(session, scope, clock).list_projects()


@router.post(
    "/{organization_id}/projects",
    response_model=ProjectResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_project(
    body: ProjectCreate, scope: ScopeDep, session: SessionDep, clock: ClockDep
) -> ProjectResponse:
    return WorkflowService(session, scope, clock).create_project(body)


@router.get("/{organization_id}/workflows", response_model=list[WorkflowResponse])
def list_workflows(scope: ScopeDep, session: SessionDep, clock: ClockDep) -> list[WorkflowResponse]:
    return WorkflowService(session, scope, clock).list_workflows()


@router.post(
    "/{organization_id}/workflows",
    response_model=WorkflowResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_workflow(
    body: WorkflowCreate, scope: ScopeDep, session: SessionDep, clock: ClockDep
) -> WorkflowResponse:
    return WorkflowService(session, scope, clock).create_workflow(body)


@router.get("/{organization_id}/workflows/{workflow_id}", response_model=WorkflowResponse)
def get_workflow(
    workflow_id: uuid.UUID, scope: ScopeDep, session: SessionDep, clock: ClockDep
) -> WorkflowResponse:
    return WorkflowService(session, scope, clock).get_workflow(workflow_id)


@router.patch("/{organization_id}/workflows/{workflow_id}", response_model=WorkflowResponse)
def update_workflow(
    workflow_id: uuid.UUID,
    body: WorkflowUpdate,
    scope: ScopeDep,
    session: SessionDep,
    clock: ClockDep,
) -> WorkflowResponse:
    return WorkflowService(session, scope, clock).update_workflow(workflow_id, body)


@router.get("/{organization_id}/members", response_model=list[MemberResponse])
def list_members(scope: ScopeDep, session: SessionDep) -> list[MemberResponse]:
    return MembershipService(session, scope).list_members()


@router.patch("/{organization_id}/members/{user_id}", status_code=status.HTTP_204_NO_CONTENT)
def change_member_role(
    user_id: uuid.UUID, body: RoleChange, scope: ScopeDep, session: SessionDep
) -> Response:
    MembershipService(session, scope).change_role(user_id, Role(body.role))
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.delete("/{organization_id}/members/{user_id}", status_code=status.HTTP_204_NO_CONTENT)
def remove_member(user_id: uuid.UUID, scope: ScopeDep, session: SessionDep) -> Response:
    MembershipService(session, scope).remove(user_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post(
    "/{organization_id}/invitations",
    response_model=InvitationCreated,
    status_code=status.HTTP_201_CREATED,
)
def create_invitation(
    body: InvitationCreate,
    scope: ScopeDep,
    session: SessionDep,
    settings: SettingsDep,
    clock: ClockDep,
) -> InvitationCreated:
    return InvitationService(session, scope, settings, clock).create(body)


@router.get("/{organization_id}/invitations", response_model=list[InvitationResponse])
def list_invitations(
    scope: ScopeDep, session: SessionDep, settings: SettingsDep, clock: ClockDep
) -> list[InvitationResponse]:
    return InvitationService(session, scope, settings, clock).list_open()


@router.delete(
    "/{organization_id}/invitations/{invitation_id}", status_code=status.HTTP_204_NO_CONTENT
)
def revoke_invitation(
    invitation_id: uuid.UUID,
    scope: ScopeDep,
    session: SessionDep,
    settings: SettingsDep,
    clock: ClockDep,
) -> Response:
    InvitationService(session, scope, settings, clock).revoke(invitation_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
