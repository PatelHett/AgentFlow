import uuid
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query, Response, status
from sqlalchemy.orm import Session

from app.api.dependencies import get_db_session, get_org_scope
from app.repositories.scoped import OrgScope
from app.schemas.memory import (
    MemoryDeleted,
    MemoryEntryDetail,
    MemoryList,
    MemorySettingsResponse,
    MemorySettingsUpdate,
)
from app.services.memory import MemoryService

router = APIRouter(prefix="/organizations/{organization_id}/memory", tags=["memory"])

SessionDep = Annotated[Session, Depends(get_db_session)]
ScopeDep = Annotated[OrgScope, Depends(get_org_scope)]


@router.get("", response_model=MemoryList)
def list_entries(
    scope: ScopeDep,
    session: SessionDep,
    entry_scope: Annotated[Literal["session", "persistent"] | None, Query(alias="scope")] = None,
    namespace: Annotated[str | None, Query(max_length=64)] = None,
    user: uuid.UUID | None = None,
    cursor: Annotated[str | None, Query(max_length=400)] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> MemoryList:
    """Metadata only (never the value): a member sees organization-wide entries and their own."""
    return MemoryService(session, scope).list(
        scope=entry_scope, namespace=namespace, user_id=user, cursor=cursor, limit=limit
    )


@router.delete("", response_model=MemoryDeleted)
def delete_namespace(
    scope: ScopeDep,
    session: SessionDep,
    namespace: Annotated[str, Query(min_length=1, max_length=64)],
) -> MemoryDeleted:
    """Delete a namespace: everything in it the caller may delete."""
    return MemoryService(session, scope).delete_namespace(namespace)


@router.get("/settings", response_model=MemorySettingsResponse)
def get_settings(scope: ScopeDep, session: SessionDep) -> MemorySettingsResponse:
    return MemoryService(session, scope).settings()


@router.put("/settings", response_model=MemorySettingsResponse)
def update_settings(
    body: MemorySettingsUpdate, scope: ScopeDep, session: SessionDep
) -> MemorySettingsResponse:
    """Admin and Owner: switch memory on or off for the organization, set the retention."""
    return MemoryService(session, scope).update_settings(body)


@router.get("/{entry_id}", response_model=MemoryEntryDetail)
def get_entry(entry_id: uuid.UUID, scope: ScopeDep, session: SessionDep) -> MemoryEntryDetail:
    return MemoryService(session, scope).get(entry_id)


@router.delete("/{entry_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_entry(entry_id: uuid.UUID, scope: ScopeDep, session: SessionDep) -> Response:
    MemoryService(session, scope).delete(entry_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
