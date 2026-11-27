import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request, Response, status
from fastapi.security import HTTPAuthorizationCredentials
from sqlalchemy.orm import Session

from agentflow_integrations import CredentialCipher
from app.api.dependencies import (
    bearer_scheme,
    get_auth_service,
    get_cipher,
    get_clock,
    get_connection_service,
    get_connector_source,
    get_db_session,
    get_google_app_service,
    get_settings,
)
from app.api.rate_limits import rate_limited
from app.core.config import Settings
from app.schemas.integrations import (
    AuthorizationStart,
    ConnectionResponse,
    GoogleAppSave,
    GoogleAppStatus,
)
from app.services.auth import AuthService, Clock
from app.services.google_app import GoogleAppService, OrgConnectors
from app.services.integrations import (
    ConnectionService,
    OAuthCallbackService,
    binding_cookie_name,
)
from app.services.tokens import hash_token

# Organization-scoped routes: the organization comes from the path and is verified by membership.
org_router = APIRouter(
    prefix="/organizations/{organization_id}/integrations", tags=["integrations"]
)
# The provider redirects the user's browser here, so there is no bearer token. The single-use,
# expiring `state` (bound to user and organization) identifies the flow, and an HttpOnly cookie set
# by start-connect proves this is the browser that started it (login-CSRF defence).
callback_router = APIRouter(prefix="/integrations", tags=["integrations"])

ServiceDep = Annotated[ConnectionService, Depends(get_connection_service)]


@org_router.post("/{provider}/connect", response_model=AuthorizationStart)
def start_connect(
    provider: str,
    service: ServiceDep,
    response: Response,
    settings: Annotated[Settings, Depends(get_settings)],
    reauthorize: Annotated[
        uuid.UUID | None,
        Query(description="An existing connection to re-authorize (needs no new plan slot)"),
    ] = None,
) -> AuthorizationStart:
    started = service.start_connect(provider, reauthorize=reauthorize)
    response.set_cookie(
        binding_cookie_name(started.state_hash),
        started.browser_binding,
        max_age=settings.oauth_state_ttl_seconds,
        path=f"/integrations/{provider}/callback",
        httponly=True,
        samesite="lax",  # Google's redirect is a top-level GET, so Lax still sends it
        secure=settings.environment not in ("development", "test"),
    )
    return AuthorizationStart(authorization_url=started.authorization_url)


@callback_router.get(
    "/{provider}/callback",
    response_model=ConnectionResponse,
    dependencies=[Depends(rate_limited("oauth_callback"))],
)
def oauth_callback(
    provider: str,
    request: Request,
    response: Response,
    session: Annotated[Session, Depends(get_db_session)],
    clock: Annotated[Clock, Depends(get_clock)],
    source: Annotated[OrgConnectors, Depends(get_connector_source)],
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
    cookie = binding_cookie_name(hash_token(state))
    result = OAuthCallbackService(session, clock, source.for_organization, cipher).complete(
        provider=provider,
        state=state,
        code=code,
        provider_error=error,
        authenticated_user_id=user_id,
        browser_binding=request.cookies.get(cookie),
    )
    response.delete_cookie(cookie, path=f"/integrations/{provider}/callback")
    return result


GoogleAppDep = Annotated[GoogleAppService, Depends(get_google_app_service)]


@org_router.get("/google-app", response_model=GoogleAppStatus)
def google_app_status(service: GoogleAppDep) -> GoogleAppStatus:
    """Every member: can people connect Gmail here? Admins also see the setup values (never the
    secret)."""
    return service.status()


@org_router.put("/google-app", response_model=GoogleAppStatus)
def save_google_app(body: GoogleAppSave, service: GoogleAppDep) -> GoogleAppStatus:
    return service.save(body)


@org_router.delete("/google-app", status_code=status.HTTP_204_NO_CONTENT)
def remove_google_app(service: GoogleAppDep) -> Response:
    service.remove()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@org_router.get("", response_model=list[ConnectionResponse])
def list_connections(
    service: ServiceDep,
    mine: Annotated[bool, Query(description="Only my own connections")] = False,
) -> list[ConnectionResponse]:
    """My connections; Admins and Owners also see everyone's (to revoke, never to use)."""
    return service.list_connections(mine_only=mine)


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
