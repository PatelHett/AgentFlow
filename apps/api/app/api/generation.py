from typing import Annotated

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from agentflow_llm import LLMProvider
from app.api.dependencies import get_db_session, get_llm_provider, get_org_scope
from app.api.rate_limits import rate_limited
from app.repositories.scoped import OrgScope
from app.schemas.generation import GenerateWorkflowRequest, SuggestConfigRequest
from app.services.generation import GenerationService
from workflow_generator import ChatTurn, ConfigSuggestion, WorkflowProposal

router = APIRouter(prefix="/organizations", tags=["generation"])

ScopeDep = Annotated[OrgScope, Depends(get_org_scope)]
ProviderDep = Annotated[LLMProvider | None, Depends(get_llm_provider)]
SessionDep = Annotated[Session, Depends(get_db_session)]


@router.post(
    "/{organization_id}/workflows/generate",
    response_model=WorkflowProposal,
    dependencies=[Depends(rate_limited("generation"))],
)
async def generate_workflow(
    body: GenerateWorkflowRequest, scope: ScopeDep, provider: ProviderDep, session: SessionDep
) -> WorkflowProposal:
    """Proposal only: nothing is saved or run. Save it through POST /workflows after editing.
    ADR-034: ``history`` and ``current_graph`` make the proposal a revision of the canvas."""
    return await GenerationService(session, scope, provider).generate(
        body.description,
        history=[ChatTurn(role=t.role, content=t.content) for t in body.history],
        current_graph=body.current_graph,
    )


@router.post(
    "/{organization_id}/workflows/suggest-config",
    response_model=ConfigSuggestion,
    dependencies=[Depends(rate_limited("generation"))],
)
async def suggest_node_config(
    body: SuggestConfigRequest, scope: ScopeDep, provider: ProviderDep, session: SessionDep
) -> ConfigSuggestion:
    """ADR-034 field fill: a validated config for one node. Nothing is saved or run."""
    return await GenerationService(session, scope, provider).suggest_config(
        node_type=body.node_type,
        node_id=body.node_id,
        instruction=body.instruction,
        current_config=body.current_config,
        graph=body.graph,
    )
