"""The usage dashboard's aggregate endpoints (read with the permission that reads executions).

Only metadata and aggregates are returned: Step and execution inputs and outputs can hold
private mail content and never leave through these endpoints.
"""

import datetime as dt
import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.api.dependencies import get_clock, get_db_session, get_org_scope
from app.repositories.insights import Window
from app.repositories.scoped import OrgScope
from app.schemas.insights import (
    ApprovalsInsight,
    FailuresInsight,
    ModelsInsight,
    Overview,
    StepsInsight,
    WorkflowsInsight,
)
from app.services.auth import Clock
from app.services.insights import InsightsService

router = APIRouter(prefix="/organizations/{organization_id}/insights", tags=["insights"])

SessionDep = Annotated[Session, Depends(get_db_session)]
ScopeDep = Annotated[OrgScope, Depends(get_org_scope)]
ClockDep = Annotated[Clock, Depends(get_clock)]


def _window(
    scope: ScopeDep,
    session: SessionDep,
    clock: ClockDep,
    since: Annotated[
        dt.datetime | None,
        Query(alias="from", description="Start (inclusive). Default: 7 days before 'to'."),
    ] = None,
    until: Annotated[
        dt.datetime | None, Query(alias="to", description="End (exclusive). Default: now.")
    ] = None,
    workflow_id: Annotated[uuid.UUID | None, Query()] = None,
) -> tuple[InsightsService, Window]:
    service = InsightsService(session, scope, clock)
    return service, service.window(since, until, workflow_id)


WindowDep = Annotated[tuple[InsightsService, Window], Depends(_window)]


@router.get("/overview", response_model=Overview)
def overview(ctx: WindowDep) -> Overview:
    """KPIs against the previous equal period, runs and usage over time, runs per trigger."""
    service, window = ctx
    return service.overview(window)


@router.get("/workflows", response_model=WorkflowsInsight)
def workflows(ctx: WindowDep) -> WorkflowsInsight:
    service, window = ctx
    return service.workflows(window)


@router.get("/models", response_model=ModelsInsight)
def models(ctx: WindowDep) -> ModelsInsight:
    """Token use, cost, calls and latency per model and per Agent."""
    service, window = ctx
    return service.models(window)


@router.get("/steps", response_model=StepsInsight)
def steps(ctx: WindowDep) -> StepsInsight:
    service, window = ctx
    return service.steps(window)


@router.get("/failures", response_model=FailuresInsight)
def failures(ctx: WindowDep) -> FailuresInsight:
    service, window = ctx
    return service.failures(window)


@router.get("/approvals", response_model=ApprovalsInsight)
def approvals(ctx: WindowDep) -> ApprovalsInsight:
    service, window = ctx
    return service.approvals(window)
