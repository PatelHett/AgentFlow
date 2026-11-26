from fastapi import FastAPI
from starlette.middleware.cors import CORSMiddleware

from agentflow_execution.json_logging import configure_logging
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
from app.core.config import Settings
from app.core.http_security import BodyLimitMiddleware, SecurityHeadersMiddleware
from app.core.rate_limit import RateLimiter
from app.core.request_logging import RequestLogMiddleware


def create_app(settings: Settings | None = None) -> FastAPI:
    # Resolving settings here makes a production process with unsafe configuration fail at start.
    settings = settings or get_settings()
    if settings.json_logs_active:
        configure_logging(
            service=settings.service_name,
            level=settings.log_level,
            secrets=settings.known_secrets(),
        )
    app = FastAPI(title="AgentFlow API")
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
    app.add_middleware(BodyLimitMiddleware, max_bytes=settings.max_request_bytes)
    app.add_middleware(SecurityHeadersMiddleware, hsts=settings.hsts_enabled)
    register_exception_handlers(app)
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
