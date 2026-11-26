import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Response, status

from app.api.dependencies import get_llm_provider_service
from app.schemas.llm_providers import (
    LLMProviderCreate,
    LLMProviderResponse,
    LLMProviderUpdate,
    ProviderPreset,
    ProviderTestResult,
)
from app.services.llm_providers import LLMProviderService

router = APIRouter(prefix="/organizations/{organization_id}/llm-providers", tags=["llm-providers"])

ServiceDep = Annotated[LLMProviderService, Depends(get_llm_provider_service)]


@router.get("", response_model=list[LLMProviderResponse])
def list_providers(service: ServiceDep) -> list[LLMProviderResponse]:
    """Every member may list; keys are never part of any response."""
    return service.list()


@router.get("/presets", response_model=list[ProviderPreset])
def list_presets(service: ServiceDep) -> list[ProviderPreset]:
    return service.presets()


@router.post("", response_model=LLMProviderResponse, status_code=status.HTTP_201_CREATED)
def create_provider(body: LLMProviderCreate, service: ServiceDep) -> LLMProviderResponse:
    return service.create(body)


@router.get("/{provider_id}", response_model=LLMProviderResponse)
def get_provider(provider_id: uuid.UUID, service: ServiceDep) -> LLMProviderResponse:
    return service.get(provider_id)


@router.patch("/{provider_id}", response_model=LLMProviderResponse)
def update_provider(
    provider_id: uuid.UUID, body: LLMProviderUpdate, service: ServiceDep
) -> LLMProviderResponse:
    return service.update(provider_id, body)


@router.delete("/{provider_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_provider(provider_id: uuid.UUID, service: ServiceDep) -> Response:
    service.delete(provider_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/{provider_id}/test", response_model=ProviderTestResult)
async def test_provider(provider_id: uuid.UUID, service: ServiceDep) -> ProviderTestResult:
    """One tiny completion against the saved provider; reports ok or a key-free error."""
    return await service.test_connection(provider_id)

