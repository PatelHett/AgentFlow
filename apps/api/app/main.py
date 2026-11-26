from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.api import (
    approvals,
    auth,
    billing,
    executions,
    generation,
    health,
    integrations,
    invitations,
    organizations,
    schedules,
    tools,
)
from app.api.dependencies import get_settings
from app.api.errors import register_exception_handlers
from app.api.headers import no_store_middleware
from app.core.log_redaction import install_access_log_redaction
from app.services.oidc import ensure_provider_allowed


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Refuse to start when the dev auth provider would be active outside dev/test."""
    settings_factory = app.dependency_overrides.get(get_settings, get_settings)
    ensure_provider_allowed(settings_factory())
    yield


def create_app() -> FastAPI:
    install_access_log_redaction()  # OAuth code/state and tokens must not reach access logs
    app = FastAPI(title="AgentFlow API", lifespan=lifespan)
    register_exception_handlers(app)
    app.middleware("http")(no_store_middleware)
    app.include_router(health.router)
    app.include_router(auth.router)
    app.include_router(organizations.router)
    app.include_router(invitations.router)
    app.include_router(generation.router)
    app.include_router(integrations.org_router)
    app.include_router(integrations.callback_router)
    app.include_router(executions.router)
    app.include_router(schedules.router)
    app.include_router(billing.org_router)
    app.include_router(billing.webhook_router)
    app.include_router(tools.router)
    app.include_router(approvals.router)
    return app


app = create_app()
