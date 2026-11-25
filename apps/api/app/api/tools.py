from typing import Annotated

from fastapi import APIRouter, Depends, Response, status
from sqlalchemy.orm import Session

from app.api.dependencies import get_db_session, get_org_scope
from app.repositories.scoped import OrgScope
from app.schemas.tools import ToolResponse
from app.services.tools import ToolService

router = APIRouter(prefix="/organizations/{organization_id}/tools", tags=["tools"])

SessionDep = Annotated[Session, Depends(get_db_session)]
ScopeDep = Annotated[OrgScope, Depends(get_org_scope)]


@router.get("", response_model=list[ToolResponse])
def list_tools(scope: ScopeDep, session: SessionDep) -> list[ToolResponse]:
    return ToolService(session, scope).list_tools()


@router.put("/{tool_name}", response_model=ToolResponse)
def enable_tool(tool_name: str, scope: ScopeDep, session: SessionDep) -> ToolResponse:
    return ToolService(session, scope).enable(tool_name)


@router.delete("/{tool_name}", status_code=status.HTTP_204_NO_CONTENT)
def disable_tool(tool_name: str, scope: ScopeDep, session: SessionDep) -> Response:
    ToolService(session, scope).disable(tool_name)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
