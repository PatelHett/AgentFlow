from typing import Annotated

from fastapi import APIRouter, Depends

from agentflow_llm import LLMProvider
from app.api.dependencies import get_llm_provider, get_org_scope
from app.repositories.scoped import OrgScope
from app.schemas.generation import GenerateWorkflowRequest
from app.services.generation import GenerationService
from workflow_generator import WorkflowProposal

router = APIRouter(prefix="/organizations", tags=["generation"])

ScopeDep = Annotated[OrgScope, Depends(get_org_scope)]
ProviderDep = Annotated[LLMProvider | None, Depends(get_llm_provider)]


@router.post("/{organization_id}/workflows/generate", response_model=WorkflowProposal)
async def generate_workflow(
    body: GenerateWorkflowRequest, scope: ScopeDep, provider: ProviderDep
) -> WorkflowProposal:
    """Proposal only: nothing is saved or run. Save it through POST /workflows after editing."""
    return await GenerationService(scope, provider).generate(body.description)
