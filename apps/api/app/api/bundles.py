"""Workflow export and import (ADR-030)."""

import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query, Request, status
from fastapi.concurrency import run_in_threadpool
from sqlalchemy.orm import Session

from agentflow_tools import ToolRegistry
from app.api.dependencies import get_db_session, get_org_scope
from app.repositories.scoped import OrgScope
from app.schemas.bundles import FinishResponse, ImportResponse, ImportStatusResponse
from app.services.bundles import BundleService
from app.services.tools import registered_tools

router = APIRouter(prefix="/organizations/{organization_id}", tags=["bundles"])


def get_tool_registry() -> ToolRegistry:
    return registered_tools()


def get_bundle_service(
    scope: Annotated[OrgScope, Depends(get_org_scope)],
    session: Annotated[Session, Depends(get_db_session)],
    registry: Annotated[ToolRegistry, Depends(get_tool_registry)],
) -> BundleService:
    return BundleService(session, scope, registry)


ServiceDep = Annotated[BundleService, Depends(get_bundle_service)]


@router.post(
    "/projects/{project_id}/imports",
    response_model=ImportResponse,
    status_code=status.HTTP_201_CREATED,
)
async def import_bundle(
    project_id: uuid.UUID, request: Request, service: ServiceDep
) -> ImportResponse:
    """Import a Bundle as a NEW Workflow in this Project. The body is the raw Bundle JSON: it is
    untrusted, so it is read as bytes and parsed strictly by the service."""
    raw = await request.body()
    return await run_in_threadpool(service.import_bundle, project_id, raw)


@router.get("/imports/{import_id}", response_model=ImportStatusResponse)
def get_import(import_id: uuid.UUID, service: ServiceDep) -> ImportStatusResponse:
    return service.get_import(import_id)


@router.post("/imports/{import_id}/finish", response_model=FinishResponse)
def finish_import(import_id: uuid.UUID, service: ServiceDep) -> FinishResponse:
    """Save Workflow Version 1 once every imported Agent has been published by a person."""
    return service.finish_import(import_id)


@router.get("/workflows/{workflow_id}/export")
def export_workflow(
    workflow_id: uuid.UUID,
    service: ServiceDep,
    version: Annotated[int | None, Query(ge=1)] = None,
) -> dict[str, Any]:
    """One Workflow Version (default: the latest) as a Bundle. Editor and above."""
    return service.export(workflow_id, version)
