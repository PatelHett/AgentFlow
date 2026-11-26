from typing import Annotated

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from agentflow_llm import LLMProvider
from app.api.dependencies import get_db_session, get_llm_provider, get_org_scope
from app.api.rate_limits import rate_limited
from app.repositories.scoped import OrgScope
from app.schemas.generation import GenerateWorkflowRequest
from app.services.generation import GenerationService
from app.services.tools import ToolService
from workflow_generator import WorkflowProposal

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
    """Proposal only: nothing is saved or run. Save it through POST /workflows after editing."""
    context = ToolService(session, scope).validation_context()
    return await GenerationService(scope, provider, context).generate(body.description)
