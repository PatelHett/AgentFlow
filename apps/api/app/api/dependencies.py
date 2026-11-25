import datetime as dt
import uuid
from collections.abc import Iterator
from functools import lru_cache
from typing import Annotated

from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import Engine
from sqlalchemy.orm import Session

from agentflow_llm import LLMProvider, OpenAIProvider, OpenAISettings
from app.core.config import Settings
from app.core.database import make_engine, make_session_factory
from app.repositories.scoped import OrgScope
from app.services.auth import AuthService, Clock, Principal
from app.services.errors import AuthenticationError
from app.services.health import HealthService
from app.services.oidc import OidcProvider, build_provider
from app.services.organizations import OrganizationService

# auto_error=False so a missing header yields our own 401 (HTTPBearer would answer 403).
bearer_scheme = HTTPBearer(auto_error=False)


@lru_cache
def get_settings() -> Settings:
    return Settings()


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


def get_oidc_provider(settings: Annotated[Settings, Depends(get_settings)]) -> OidcProvider:
    return build_provider(settings)


def get_auth_service(
    session: Annotated[Session, Depends(get_db_session)],
    settings: Annotated[Settings, Depends(get_settings)],
    provider: Annotated[OidcProvider, Depends(get_oidc_provider)],
    clock: Annotated[Clock, Depends(get_clock)],
) -> AuthService:
    return AuthService(session, settings, provider, clock)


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


def get_llm_provider(
    settings: Annotated[OpenAISettings, Depends(get_llm_settings)],
) -> LLMProvider | None:
    """None when no API key is configured; the service answers 503 after authorizing the caller."""
    if settings.openai_api_key is None:
        return None
    return OpenAIProvider(settings)
