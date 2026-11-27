import asyncio
import contextlib
import datetime as dt
import uuid
from collections.abc import Awaitable, Callable, Iterator, Mapping
from contextlib import AbstractContextManager
from functools import lru_cache
from typing import Annotated

import httpx
from fastapi import Depends, HTTPException, Request, Response, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import Engine
from sqlalchemy.orm import Session

from agentflow_execution import new_trace_id, valid_trace_id
from agentflow_integrations import (
    CredentialCipher,
    CredentialError,
    GmailConnector,
    GoogleClientConfig,
)
from agentflow_integrations.connector import Connector
from agentflow_llm import (
    LayeredProviderResolver,
    LLMConfigurationError,
    LLMProvider,
    LLMProviderResolver,
    OpenAISettings,
)
from app.core.config import Settings, load_settings
from app.core.database import make_engine, make_session_factory
from app.repositories.scoped import OrgScope
from app.services.approvals import ApprovalSignaler
from app.services.auth import AuthService, Clock, Principal
from app.services.dispatch import TemporalExecutionDispatcher, TemporalScheduleBackend
from app.services.errors import AuthenticationError
from app.services.executions import ExecutionDispatcher
from app.services.google_app import GoogleAppService, OrgConnectors
from app.services.health import HealthService
from app.services.integrations import ConnectionService
from app.services.llm_providers import DatabaseOrganizationProviderSource, LLMProviderService
from app.services.oidc import build_provider
from app.services.organizations import OrganizationService
from app.services.schedules import ScheduleBackend

# auto_error=False so a missing header yields our own 401 (HTTPBearer would answer 403).
bearer_scheme = HTTPBearer(auto_error=False)


@lru_cache
def get_settings() -> Settings:
    return load_settings()


def get_health_service(settings: Annotated[Settings, Depends(get_settings)]) -> HealthService:
    return HealthService(service_name=settings.service_name, version=settings.service_version)


def get_clock() -> Clock:
    return lambda: dt.datetime.now(dt.UTC)


@lru_cache
def _engine(database_url: str) -> Engine:
    return make_engine(database_url)


def get_db_session(settings: Annotated[Settings, Depends(get_settings)]) -> Iterator[Session]:
    if not settings.database_url:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "database is not configured")
    session = make_session_factory(_engine(settings.database_url))()
    try:
        yield session
    finally:
        session.close()


def get_auth_service(
    session: Annotated[Session, Depends(get_db_session)],
    settings: Annotated[Settings, Depends(get_settings)],
    clock: Annotated[Clock, Depends(get_clock)],
) -> AuthService:
    # The identity provider is only built when a login actually needs it, so a provider problem
    # can never turn every authenticated route into a 500.
    return AuthService(session, settings, lambda: build_provider(settings), clock)


def get_principal(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer_scheme)],
    auth: Annotated[AuthService, Depends(get_auth_service)],
) -> Principal:
    """Every protected route depends on this: no valid live session, no access (default-deny)."""
    if credentials is None:
        raise AuthenticationError("missing bearer token")
    return auth.authenticate(credentials.credentials)


def get_org_scope(
    organization_id: uuid.UUID,
    principal: Annotated[Principal, Depends(get_principal)],
    session: Annotated[Session, Depends(get_db_session)],
) -> OrgScope:
    """Turn the path's organization id into an OrgScope only if the principal is a member."""
    return OrganizationService(session).open_scope(principal, organization_id)


def get_llm_settings() -> OpenAISettings:
    return OpenAISettings()


@lru_cache
def _http_client() -> httpx.Client:
    return httpx.Client(timeout=httpx.Timeout(10.0), follow_redirects=False)


def get_http_client() -> httpx.Client:
    return _http_client()


def get_connectors(
    settings: Annotated[Settings, Depends(get_settings)],
    http: Annotated[httpx.Client, Depends(get_http_client)],
) -> Mapping[str, Connector]:
    """Connectors that are configured on this server (a provider without credentials is absent)."""
    connectors: dict[str, Connector] = {}
    if settings.google_client_id and settings.google_client_secret is not None:
        config = GoogleClientConfig(
            client_id=settings.google_client_id,
            client_secret=settings.google_client_secret.get_secret_value(),
            redirect_uri=settings.google_redirect_uri,
        )
        connectors["gmail"] = GmailConnector(config, http)
    return connectors


def get_cipher(settings: Annotated[Settings, Depends(get_settings)]) -> CredentialCipher | None:
    if settings.encryption_keys is None:
        return None
    try:
        return CredentialCipher.from_setting(settings.encryption_keys.get_secret_value())
    except CredentialError:
        # A malformed key setting behaves like a missing one: 503, never a 500 or a leaked key.
        return None


def get_connector_source(
    session: Annotated[Session, Depends(get_db_session)],
    cipher: Annotated[CredentialCipher | None, Depends(get_cipher)],
    http: Annotated[httpx.Client, Depends(get_http_client)],
    environment: Annotated[Mapping[str, Connector], Depends(get_connectors)],
) -> OrgConnectors:
    """Connectors per organization (ADR-033): its own Google app, else the server's environment."""
    return OrgConnectors(session, cipher, http, environment)


def get_llm_http_client() -> httpx.AsyncClient | None:
    """None: each provider builds its own client. Tests override this with a fake transport."""
    return None


def get_llm_resolver(
    scope: Annotated[OrgScope, Depends(get_org_scope)],
    session: Annotated[Session, Depends(get_db_session)],
    cipher: Annotated[CredentialCipher | None, Depends(get_cipher)],
    settings: Annotated[OpenAISettings, Depends(get_llm_settings)],
    http: Annotated[httpx.AsyncClient | None, Depends(get_llm_http_client)],
) -> LLMProviderResolver:
    """ADR-023's layered resolver for this organization (Agent config, organization default,
    environment). The Agent publish path and the Playground (ADR-020) depend on it."""
    return LayeredProviderResolver(
        DatabaseOrganizationProviderSource(session, scope, cipher), settings, http_client=http
    )


def get_llm_provider(
    scope: Annotated[OrgScope, Depends(get_org_scope)],
    resolver: Annotated[LLMProviderResolver, Depends(get_llm_resolver)],
) -> LLMProvider | None:
    """The provider for this organization: Agent config (none for the generator), then the
    organization default, then the environment (ADR-023). None when nothing is configured; the
    service answers 503 after authorizing the caller."""
    try:
        return resolver.resolve_llm_provider(scope.organization_id).provider
    except LLMConfigurationError:
        return None


def get_llm_provider_service(
    scope: Annotated[OrgScope, Depends(get_org_scope)],
    session: Annotated[Session, Depends(get_db_session)],
    cipher: Annotated[CredentialCipher | None, Depends(get_cipher)],
    settings: Annotated[Settings, Depends(get_settings)],
    http: Annotated[httpx.AsyncClient | None, Depends(get_llm_http_client)],
) -> LLMProviderService:
    return LLMProviderService(
        session, scope, cipher, environment=settings.environment, http_client=http
    )


def get_google_app_service(
    scope: Annotated[OrgScope, Depends(get_org_scope)],
    session: Annotated[Session, Depends(get_db_session)],
    cipher: Annotated[CredentialCipher | None, Depends(get_cipher)],
    environment: Annotated[Mapping[str, Connector], Depends(get_connectors)],
) -> GoogleAppService:
    return GoogleAppService(session, scope, cipher, environment_configured="gmail" in environment)


def get_connection_service(
    scope: Annotated[OrgScope, Depends(get_org_scope)],
    session: Annotated[Session, Depends(get_db_session)],
    clock: Annotated[Clock, Depends(get_clock)],
    settings: Annotated[Settings, Depends(get_settings)],
    source: Annotated[OrgConnectors, Depends(get_connector_source)],
    cipher: Annotated[CredentialCipher | None, Depends(get_cipher)],
) -> ConnectionService:
    return ConnectionService(
        session,
        scope,
        clock,
        source.for_organization(scope.organization_id),
        cipher,
        dt.timedelta(seconds=settings.oauth_state_ttl_seconds),
    )


@lru_cache
def _dispatcher(
    address: str, namespace: str, task_queue: str, timeout_seconds: int
) -> TemporalExecutionDispatcher:
    return TemporalExecutionDispatcher(address, namespace, task_queue, timeout_seconds)


def get_execution_dispatcher(
    settings: Annotated[Settings, Depends(get_settings)],
) -> ExecutionDispatcher:
    return _dispatcher(
        settings.temporal_address,
        settings.temporal_namespace,
        settings.task_queue,
        settings.execution_timeout_seconds,
    )


def get_approval_signaler(
    settings: Annotated[Settings, Depends(get_settings)],
) -> ApprovalSignaler:
    """The same Temporal client as the dispatcher: it only wakes a waiting workflow."""
    return _dispatcher(
        settings.temporal_address,
        settings.temporal_namespace,
        settings.task_queue,
        settings.execution_timeout_seconds,
    )


TRACE_HEADER = "X-Trace-Id"


def get_trace_id(request: Request, response: Response) -> str:
    """The request's trace id: the caller's ``X-Trace-Id`` if well formed, else a fresh one.

    It is echoed in the response header, stored on executions started by this request and handed
    to the workflow, the activities and the LLM calls (ADR-016).
    """
    trace_id = getattr(request.state, "trace_id", None)  # set by RequestLogMiddleware
    if trace_id is None:
        supplied = request.headers.get(TRACE_HEADER, "").strip().lower()
        trace_id = supplied if valid_trace_id(supplied) else new_trace_id()
    response.headers[TRACE_HEADER] = trace_id
    return trace_id


def get_stream_session_factory(
    settings: Annotated[Settings, Depends(get_settings)],
) -> Callable[[], AbstractContextManager[Session]]:
    """Fresh short-lived sessions for the SSE poll loop (the request's own session is closed
    when the handler returns, long before a stream ends)."""
    if not settings.database_url:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "database is not configured")
    factory = make_session_factory(_engine(settings.database_url))

    def open_session() -> AbstractContextManager[Session]:
        return contextlib.closing(factory())

    return open_session


def get_stream_sleep() -> Callable[[float], Awaitable[None]]:
    return asyncio.sleep


@lru_cache
def _schedule_backend(address: str, namespace: str, task_queue: str) -> TemporalScheduleBackend:
    return TemporalScheduleBackend(address, namespace, task_queue)


def get_schedule_backend(
    settings: Annotated[Settings, Depends(get_settings)],
) -> ScheduleBackend:
    return _schedule_backend(
        settings.temporal_address, settings.temporal_namespace, settings.task_queue
    )
