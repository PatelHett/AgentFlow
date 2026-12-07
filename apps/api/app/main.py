from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from starlette.middleware.cors import CORSMiddleware

from agentflow_execution.json_logging import configure_logging
from app.api import (
    agents,
    approvals,
    auth,
    billing,
    bundles,
    executions,
    generation,
    health,
    insights,
    integrations,
    invitations,
    llm_providers,
    memory,
    organizations,
    schedules,
    templates,
    tools,
    webhooks,
)
from app.api.dependencies import get_settings
from app.api.errors import register_exception_handlers
from app.api.headers import no_store_middleware
from app.core.config import Settings
from app.core.http_security import BodyLimitMiddleware, SecurityHeadersMiddleware
from app.core.log_redaction import install_access_log_redaction
from app.core.rate_limit import RateLimiter
from app.core.request_logging import RequestLogMiddleware
from app.services.oidc import ensure_provider_allowed


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Refuse to start when the dev auth provider would be active outside dev/test."""
    settings_factory = app.dependency_overrides.get(get_settings, get_settings)
    ensure_provider_allowed(settings_factory())
    yield


def create_app(settings: Settings | None = None) -> FastAPI:
    # Resolving settings here makes a production process with unsafe configuration fail at start.
    settings = settings or get_settings()
    if settings.json_logs_active:
        configure_logging(
            service=settings.service_name,
            level=settings.log_level,
            secrets=settings.known_secrets(),
        )
    install_access_log_redaction()  # OAuth code/state and tokens must not reach access logs
    app = FastAPI(title="AgentFlow API", lifespan=lifespan)
    app.state.settings = settings
    app.state.rate_limiter = RateLimiter()
    # add_middleware puts the last one added outermost: headers wrap everything, including the
    # 413 and CORS refusals.
    if settings.cors_origins:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=settings.cors_origins,
            allow_methods=["GET", "POST", "PATCH", "PUT", "DELETE"],
            allow_headers=["authorization", "content-type", "x-trace-id", "last-event-id"],
            expose_headers=["x-trace-id", "retry-after"],
            allow_credentials=False,  # bearer tokens only; the API never relies on cookies
            max_age=600,
        )
    app.add_middleware(RequestLogMiddleware)
    app.add_middleware(
        BodyLimitMiddleware,
        max_bytes=settings.max_request_bytes,
        typed_rejections=(("/imports", "bundle_too_large"),),
    )
    app.add_middleware(SecurityHeadersMiddleware, hsts=settings.hsts_enabled)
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
    app.include_router(insights.router)
    app.include_router(schedules.router)
    app.include_router(billing.org_router)
    app.include_router(billing.webhook_router)
    app.include_router(tools.router)
    app.include_router(llm_providers.router)
    app.include_router(approvals.router)
    app.include_router(agents.router)
    app.include_router(bundles.router)
    app.include_router(templates.router)
    app.include_router(webhooks.org_router)
    app.include_router(webhooks.hooks_router)
    app.include_router(memory.router)
    return app


app = create_app()
