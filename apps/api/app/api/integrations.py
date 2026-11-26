import uuid
from collections.abc import Mapping
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Response, status
from fastapi.security import HTTPAuthorizationCredentials
from sqlalchemy.orm import Session

from agentflow_integrations import CredentialCipher
from agentflow_integrations.connector import Connector
from app.api.dependencies import (
    bearer_scheme,
    get_auth_service,
    get_cipher,
    get_clock,
    get_connection_service,
    get_connectors,
    get_db_session,
)
from app.api.rate_limits import rate_limited
from app.schemas.integrations import AuthorizationStart, ConnectionResponse
from app.services.auth import AuthService, Clock
from app.services.integrations import ConnectionService, OAuthCallbackService

# Organization-scoped routes: the organization comes from the path and is verified by membership.
org_router = APIRouter(
    prefix="/organizations/{organization_id}/integrations", tags=["integrations"]
)
# The provider redirects the user's browser here, so there is no bearer token: the single-use,
# expiring `state` (bound to user and organization) is what authenticates the request.
callback_router = APIRouter(prefix="/integrations", tags=["integrations"])

ServiceDep = Annotated[ConnectionService, Depends(get_connection_service)]


@org_router.post("/{provider}/connect", response_model=AuthorizationStart)
def start_connect(provider: str, service: ServiceDep) -> AuthorizationStart:
    return AuthorizationStart(authorization_url=service.start_connect(provider))


@callback_router.get(
    "/{provider}/callback",
    response_model=ConnectionResponse,
    dependencies=[Depends(rate_limited("oauth_callback"))],
)
def oauth_callback(
    provider: str,
    session: Annotated[Session, Depends(get_db_session)],
    clock: Annotated[Clock, Depends(get_clock)],
    connectors: Annotated[Mapping[str, Connector], Depends(get_connectors)],
    cipher: Annotated[CredentialCipher | None, Depends(get_cipher)],
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer_scheme)],
    auth: Annotated[AuthService, Depends(get_auth_service)],
    state: Annotated[str, Query(min_length=1, max_length=256)],
    code: Annotated[str | None, Query(max_length=2048)] = None,
    error: Annotated[str | None, Query(max_length=256)] = None,
) -> ConnectionResponse:
    user_id: uuid.UUID | None = None
    if credentials is not None:
        # A browser that also carries a session must be the user who started the flow.
        user_id = auth.authenticate(credentials.credentials).user_id
    return OAuthCallbackService(session, clock, connectors, cipher).complete(
        provider=provider,
        state=state,
        code=code,
        provider_error=error,
        authenticated_user_id=user_id,
    )


@org_router.get("", response_model=list[ConnectionResponse])
def list_connections(service: ServiceDep) -> list[ConnectionResponse]:
    return service.list_connections()


@org_router.get("/{connection_id}", response_model=ConnectionResponse)
def get_connection(connection_id: uuid.UUID, service: ServiceDep) -> ConnectionResponse:
    return service.get(connection_id)


@org_router.delete("/{connection_id}", status_code=status.HTTP_204_NO_CONTENT)
def disconnect(connection_id: uuid.UUID, service: ServiceDep) -> Response:
    service.disconnect(connection_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@org_router.post("/{connection_id}/check", response_model=ConnectionResponse)
def check_connection(connection_id: uuid.UUID, service: ServiceDep) -> ConnectionResponse:
    return service.check(connection_id)
