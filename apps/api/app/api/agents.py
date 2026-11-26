import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Header, Query, Response, status
from sqlalchemy.orm import Session

from agentflow_llm import LLMProviderResolver
from agentflow_tools import ToolRegistry
from agentflow_tools.agent_config import AgentSettings
from app.api.dependencies import (
    get_clock,
    get_db_session,
    get_llm_resolver,
    get_org_scope,
    get_trace_id,
)
from app.repositories.scoped import OrgScope
from app.schemas.agents import (
    AgentResponse,
    AgentVersionResponse,
    PlaygroundRequest,
    PlaygroundResponse,
    PublishRequest,
)
from app.services.agent_errors import PreconditionRequiredError
from app.services.agent_playground import PlaygroundService
from app.services.agents import VERSION_PAGE, AgentService
from app.services.auth import Clock
from app.services.tools import registered_tools

router = APIRouter(prefix="/organizations/{organization_id}/agents", tags=["agents"])


def get_tool_registry() -> ToolRegistry:
    return registered_tools()


def get_provider_resolver(
    resolver: Annotated[LLMProviderResolver, Depends(get_llm_resolver)],
) -> LLMProviderResolver:
    """ADR-023's organization-aware resolver (Agent config, organization default, environment)."""
    return resolver


def get_agent_service(
    scope: Annotated[OrgScope, Depends(get_org_scope)],
    session: Annotated[Session, Depends(get_db_session)],
    registry: Annotated[ToolRegistry, Depends(get_tool_registry)],
    resolver: Annotated[LLMProviderResolver, Depends(get_provider_resolver)],
) -> AgentService:
    return AgentService(session, scope, registry, resolver)


ServiceDep = Annotated[AgentService, Depends(get_agent_service)]


def _revision(if_match: str | None) -> int:
    if if_match is None:
        raise PreconditionRequiredError
    try:
        return int(if_match.strip().strip('"'))
    except ValueError:
        raise PreconditionRequiredError from None


@router.post("", response_model=AgentResponse, status_code=status.HTTP_201_CREATED)
def create_agent(body: AgentSettings, service: ServiceDep) -> AgentResponse:
    return service.create(body)


@router.get("", response_model=list[AgentResponse])
def list_agents(
    service: ServiceDep,
    include_archived: bool = False,
    limit: Annotated[int, Query(ge=1, le=200)] = 100,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> list[AgentResponse]:
    return service.list_agents(include_archived=include_archived, limit=limit, offset=offset)


@router.get("/{agent_id}", response_model=AgentResponse)
def get_agent(agent_id: uuid.UUID, service: ServiceDep) -> AgentResponse:
    return service.get(agent_id)


@router.patch("/{agent_id}/draft", response_model=AgentResponse)
def save_draft(
    agent_id: uuid.UUID,
    body: AgentSettings,
    service: ServiceDep,
    response: Response,
    if_match: Annotated[str | None, Header()] = None,
) -> AgentResponse:
    saved = service.save_draft(agent_id, body, _revision(if_match))
    response.headers["ETag"] = f'"{saved.revision}"'
    return saved


@router.post(
    "/{agent_id}/publish", response_model=AgentVersionResponse, status_code=status.HTTP_201_CREATED
)
def publish_agent(
    agent_id: uuid.UUID, body: PublishRequest, service: ServiceDep
) -> AgentVersionResponse:
    return service.publish(agent_id, body.change_note, body.confirm_prompt_reviewed)


@router.get("/{agent_id}/versions", response_model=list[AgentVersionResponse])
def list_versions(
    agent_id: uuid.UUID,
    service: ServiceDep,
    limit: Annotated[int, Query(ge=1, le=VERSION_PAGE)] = VERSION_PAGE,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> list[AgentVersionResponse]:
    return service.list_versions(agent_id, limit=limit, offset=offset)


@router.get("/{agent_id}/versions/{number}", response_model=AgentVersionResponse)
def get_version(agent_id: uuid.UUID, number: int, service: ServiceDep) -> AgentVersionResponse:
    return service.get_version(agent_id, number)


@router.post("/{agent_id}/versions/{number}/restore", response_model=AgentResponse)
def restore_version(agent_id: uuid.UUID, number: int, service: ServiceDep) -> AgentResponse:
    return service.restore(agent_id, number)


@router.post("/{agent_id}/archive", response_model=AgentResponse)
def archive_agent(agent_id: uuid.UUID, service: ServiceDep) -> AgentResponse:
    return service.archive(agent_id)


@router.delete("/{agent_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_agent(agent_id: uuid.UUID, service: ServiceDep) -> Response:
    service.delete(agent_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


def get_playground_service(
    scope: Annotated[OrgScope, Depends(get_org_scope)],
    session: Annotated[Session, Depends(get_db_session)],
    clock: Annotated[Clock, Depends(get_clock)],
    registry: Annotated[ToolRegistry, Depends(get_tool_registry)],
    resolver: Annotated[LLMProviderResolver, Depends(get_provider_resolver)],
) -> PlaygroundService:
    return PlaygroundService(session, scope, clock, registry, resolver)


@router.post("/{agent_id}/playground", response_model=PlaygroundResponse)
def run_playground(
    agent_id: uuid.UUID,
    body: PlaygroundRequest,
    service: Annotated[PlaygroundService, Depends(get_playground_service)],
    trace_id: Annotated[str, Depends(get_trace_id)],
) -> PlaygroundResponse:
    """Run the Draft against a test input. Sensitive Tools are never executed."""
    return service.run(agent_id, body.input, trace_id)
