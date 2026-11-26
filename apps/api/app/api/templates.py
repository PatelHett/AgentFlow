"""Workflow Templates (ADR-029)."""

import uuid
from functools import lru_cache
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query, Response, status
from sqlalchemy.orm import Session

from agentflow_tools import ToolRegistry
from app.api.dependencies import get_db_session, get_org_scope
from app.repositories.scoped import OrgScope
from app.schemas.bundles import (
    CloneReport,
    CloneRequest,
    TemplateCreate,
    TemplateList,
    TemplateSummary,
)
from app.services.template_catalog import BuiltinCatalog
from app.services.templates import PAGE_SIZE, TemplateService
from app.services.tools import registered_tools

router = APIRouter(prefix="/organizations/{organization_id}", tags=["templates"])


@lru_cache
def _default_catalog() -> BuiltinCatalog:
    return BuiltinCatalog()


def get_builtin_catalog() -> BuiltinCatalog:
    """The built-in Template files of this repository (tests override it with a temp folder)."""
    return _default_catalog()


def get_template_service(
    scope: Annotated[OrgScope, Depends(get_org_scope)],
    session: Annotated[Session, Depends(get_db_session)],
    catalog: Annotated[BuiltinCatalog, Depends(get_builtin_catalog)],
) -> TemplateService:
    registry: ToolRegistry = registered_tools()
    return TemplateService(session, scope, registry, catalog)


ServiceDep = Annotated[TemplateService, Depends(get_template_service)]


@router.get("/templates", response_model=TemplateList)
def list_templates(
    service: ServiceDep,
    limit: Annotated[int, Query(ge=1, le=PAGE_SIZE)] = PAGE_SIZE,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> TemplateList:
    return service.list(limit=limit, offset=offset)


@router.post("/templates", response_model=TemplateSummary, status_code=status.HTTP_201_CREATED)
def create_template(body: TemplateCreate, service: ServiceDep) -> TemplateSummary:
    """Save a Workflow Version as an organization Template (Admin and Owner)."""
    return service.create(body)


@router.post(
    "/templates/builtin/{slug}/clone",
    response_model=CloneReport,
    status_code=status.HTTP_201_CREATED,
)
def clone_builtin(slug: str, body: CloneRequest, service: ServiceDep) -> CloneReport:
    return service.clone_builtin(slug, body.project_id, body.template_version)


@router.post(
    "/templates/{template_id}/clone",
    response_model=CloneReport,
    status_code=status.HTTP_201_CREATED,
)
def clone_template(template_id: uuid.UUID, body: CloneRequest, service: ServiceDep) -> CloneReport:
    return service.clone_organization(template_id, body.project_id)


@router.post("/templates/{template_id}/publish", response_model=TemplateSummary)
def publish_template(template_id: uuid.UUID, service: ServiceDep) -> TemplateSummary:
    return service.publish(template_id)


@router.post("/templates/{template_id}/unpublish", response_model=TemplateSummary)
def unpublish_template(template_id: uuid.UUID, service: ServiceDep) -> TemplateSummary:
    return service.unpublish(template_id)


@router.delete("/templates/{template_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_template(template_id: uuid.UUID, service: ServiceDep) -> Response:
    service.delete(template_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/workflows/{workflow_id}/template-origin")
def template_origin(workflow_id: uuid.UUID, service: ServiceDep) -> dict[str, Any]:
    """Where a Workflow was cloned from, and whether a newer built-in version exists."""
    return service.origin(workflow_id)
