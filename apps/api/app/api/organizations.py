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
    ValidateRequest,
    VersionCreate,
    VersionResponse,
    VersionSummary,
    WorkflowCreate,
    WorkflowResponse,
    WorkflowUpdate,
)
from app.services.auth import Clock, Principal
from app.services.invitations import InvitationService
from app.services.organizations import MembershipService, OrganizationService
from app.services.workflow_versions import WorkflowVersionService
from app.services.workflows import WorkflowService
from workflow_schema import ValidationReport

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
def list_workflows(
    scope: ScopeDep, session: SessionDep, clock: ClockDep, include_archived: bool = False
) -> list[WorkflowResponse]:
    return WorkflowService(session, scope, clock).list_workflows(include_archived=include_archived)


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


@router.delete("/{organization_id}/workflows/{workflow_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_workflow(
    workflow_id: uuid.UUID, scope: ScopeDep, session: SessionDep, clock: ClockDep
) -> Response:
    """Delete a workflow (an archive: its past Executions stay readable)."""
    WorkflowService(session, scope, clock).delete_workflow(workflow_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get(
    "/{organization_id}/workflows/{workflow_id}/versions", response_model=list[VersionSummary]
)
def list_versions(
    workflow_id: uuid.UUID, scope: ScopeDep, session: SessionDep
) -> list[VersionSummary]:
    return WorkflowVersionService(session, scope).list(workflow_id)


@router.post(
    "/{organization_id}/workflows/{workflow_id}/versions",
    response_model=VersionResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_version(
    workflow_id: uuid.UUID, body: VersionCreate, scope: ScopeDep, session: SessionDep
) -> VersionResponse:
    return WorkflowVersionService(session, scope).create(workflow_id, body)


# "latest" is declared before the numeric route so it is not parsed as a version number.
@router.get(
    "/{organization_id}/workflows/{workflow_id}/versions/latest", response_model=VersionResponse
)
def get_latest_version(
    workflow_id: uuid.UUID, scope: ScopeDep, session: SessionDep
) -> VersionResponse:
    return WorkflowVersionService(session, scope).latest(workflow_id)


@router.get(
    "/{organization_id}/workflows/{workflow_id}/versions/{version_number}",
    response_model=VersionResponse,
)
def get_version(
    workflow_id: uuid.UUID, version_number: int, scope: ScopeDep, session: SessionDep
) -> VersionResponse:
    return WorkflowVersionService(session, scope).get(workflow_id, version_number)


@router.post("/{organization_id}/workflows/{workflow_id}/validate", response_model=ValidationReport)
def validate_definition(
    workflow_id: uuid.UUID, body: ValidateRequest, scope: ScopeDep, session: SessionDep
) -> ValidationReport:
    return WorkflowVersionService(session, scope).validate(workflow_id, body)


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
