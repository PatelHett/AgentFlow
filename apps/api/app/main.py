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
from app.api.errors import register_exception_handlers


def create_app() -> FastAPI:
    app = FastAPI(title="AgentFlow API")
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
