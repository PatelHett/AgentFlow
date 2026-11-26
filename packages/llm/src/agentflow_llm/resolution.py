"""Provider resolution (ADR-023): Agent configuration, then the organization default, then the
environment. This is the seam ADR-020 (Agent model fields) and ADR-009/019 (generator) call.

The package stays free of database code: the organization's providers arrive through the
``OrganizationProviderSource`` protocol (the API and the worker each implement it, decrypting the
stored key themselves).
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator, Callable, Iterable, Sequence
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Literal, Protocol

import httpx
from pydantic import BaseModel, ConfigDict, Field, SecretStr

from agentflow_llm.capabilities import (
    DEFAULT_MODEL_REGISTRY,
    Capability,
    ModelCapabilities,
    ModelRegistry,
)
from agentflow_llm.errors import LLMConfigurationError
from agentflow_llm.mock import MockProvider
from agentflow_llm.models import LLMRequest, LLMResponse, StreamChunk, StructuredResponse
from agentflow_llm.ollama_provider import OllamaConfig, OllamaProvider
from agentflow_llm.openai_compatible import OpenAICompatibleConfig, OpenAICompatibleProvider
from agentflow_llm.openai_provider import OpenAIProvider
from agentflow_llm.provider import LLMProvider
from agentflow_llm.settings import OpenAISettings


class ProviderType(StrEnum):
    OPENAI_COMPATIBLE = "openai_compatible"
    OPENAI = "openai"
    OLLAMA = "ollama"
    MOCK = "mock"


class ProviderSpec(BaseModel):
    """One configured provider. ``api_key`` is a SecretStr: it never shows in a repr or dump."""

    model_config = ConfigDict(frozen=True)

    type: ProviderType
    name: str
    base_url: str | None = None
    default_model: str | None = None
    api_key: SecretStr | None = None
    extra_headers: dict[str, str] = Field(default_factory=dict, repr=False)
    is_default: bool = False


@dataclass(frozen=True)
class RequestedProvider:
    """What an Agent Version asks for (ADR-020): a provider name or type and/or a model."""

    provider: str | None = None
    model: str | None = None


@dataclass(frozen=True)
class ResolvedProvider:
    provider: LLMProvider = field(repr=False)
    provider_type: ProviderType
    provider_name: str
    model: str | None  # recorded on the Step (ADR-020)
    capabilities: ModelCapabilities
    source: Literal["agent", "organization", "environment"]


class OrganizationProviderSource(Protocol):
    def enabled_providers(self, organization_id: uuid.UUID) -> Sequence[ProviderSpec]: ...


class LLMProviderResolver(Protocol):
    """Minimal resolver interface (ADR-023). ADR-020 and the generator depend on this only."""

    def resolve_llm_provider(
        self,
        organization_id: uuid.UUID,
        requested: RequestedProvider | None = None,
        *,
        needs: Iterable[Capability] = (),
    ) -> ResolvedProvider: ...


def build_provider(
    spec: ProviderSpec,
    *,
    env: OpenAISettings | None = None,
    http_client: httpx.AsyncClient | None = None,
) -> LLMProvider:
    env = env or OpenAISettings(_env_file=None)
    match spec.type:
        case ProviderType.OPENAI_COMPATIBLE:
            if not spec.base_url or not spec.default_model:
                raise LLMConfigurationError(f"Provider {spec.name!r} needs a base URL and a model")
            return OpenAICompatibleProvider(
                OpenAICompatibleConfig(
                    base_url=spec.base_url,
                    api_key=spec.api_key,
                    default_model=spec.default_model,
                    extra_headers=spec.extra_headers,
                    timeout_seconds=env.llm_timeout_seconds,
                    max_retries=env.llm_max_retries,
                    retry_base_delay_seconds=env.llm_retry_base_delay_seconds,
                ),
                http_client=http_client,
            )
        case ProviderType.OPENAI:
            if spec.api_key is None:
                raise LLMConfigurationError("Provider 'openai' has no API key")
            return OpenAIProvider(
                env.model_copy(
                    update={
                        "openai_api_key": spec.api_key,
                        "openai_base_url": spec.base_url or env.openai_base_url,
                        "llm_model": spec.default_model or env.llm_model,
                    }
                ),
                http_client=http_client,
            )
        case ProviderType.OLLAMA:
            return OllamaProvider(
                OllamaConfig(
                    base_url=spec.base_url or env.ollama_base_url,
                    default_model=spec.default_model or env.ollama_model,
                    timeout_seconds=env.ollama_timeout_seconds,
                ),
                http_client=http_client,
            )
        case ProviderType.MOCK:
            return MockProvider(spec.default_model or "mock-model")


class LayeredProviderResolver:
    def __init__(
        self,
        organizations: OrganizationProviderSource,
        env: OpenAISettings,
        *,
        registry: ModelRegistry = DEFAULT_MODEL_REGISTRY,
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        self._organizations = organizations
        self._env = env
        self._registry = registry
        self._http = http_client

    def _environment_spec(self, type_name: str | None = None) -> ProviderSpec:
        chosen = type_name or self._env.llm_provider
        if chosen == "openai":
            if self._env.openai_api_key is None:
                raise LLMConfigurationError(
                    "Provider 'openai' is not configured (AGENTFLOW_OPENAI_API_KEY is not set)"
                )
            return ProviderSpec(
                type=ProviderType.OPENAI,
                name="openai",
                base_url=self._env.openai_base_url,
                default_model=self._env.llm_model,
                api_key=self._env.openai_api_key,
            )
        if chosen == "ollama":
            return ProviderSpec(
                type=ProviderType.OLLAMA,
                name="ollama",
                base_url=self._env.ollama_base_url,
                default_model=self._env.ollama_model,
            )
        if chosen == "mock":
            return ProviderSpec(type=ProviderType.MOCK, name="mock")
        raise LLMConfigurationError(f"Provider {chosen!r} is not configured")

    def _select(
        self, organization_id: uuid.UUID, requested: RequestedProvider
    ) -> tuple[ProviderSpec, Literal["agent", "organization", "environment"]]:
        specs = self._organizations.enabled_providers(organization_id)
        if requested.provider:  # 1. the Agent Version's own choice
            wanted = requested.provider.casefold()
            for spec in specs:
                if spec.name.casefold() == wanted:
                    return spec, "agent"
            for spec in specs:
                if spec.type.value == wanted:
                    return spec, "agent"
            if wanted in {"openai", "ollama", "mock"}:
                return self._environment_spec(wanted), "agent"
            raise LLMConfigurationError(f"Provider {requested.provider!r} is not configured")
        for spec in specs:  # 2. the organization default
            if spec.is_default:
                return spec, "organization"
        return self._environment_spec(), "environment"  # 3. the environment

    def resolve_llm_provider(
        self,
        organization_id: uuid.UUID,
        requested: RequestedProvider | None = None,
        *,
        needs: Iterable[Capability] = (),
    ) -> ResolvedProvider:
        requested = requested or RequestedProvider()
        spec, source = self._select(organization_id, requested)
        model = requested.model or spec.default_model
        # The mock provider is a test double and supports everything.
        capabilities = (
            ModelCapabilities(tool_calling=True, json_output=True, schema_output=True)
            if spec.type is ProviderType.MOCK
            else self._registry.require(model, needs)
        )
        provider = build_provider(spec, env=self._env, http_client=self._http)
        return ResolvedProvider(
            provider=_ModelPinned(provider, model) if requested.model else provider,
            provider_type=spec.type,
            provider_name=spec.name,
            model=model,
            capabilities=capabilities,
            source=source,
        )


class _ModelPinned:
    """Applies the Agent's requested model to every call that does not name one."""

    def __init__(self, inner: LLMProvider, model: str | None) -> None:
        self._inner = inner
        self._model = model

    def _pin(self, request: LLMRequest) -> LLMRequest:
        return request if request.model else request.model_copy(update={"model": self._model})

    async def complete(self, request: LLMRequest) -> LLMResponse:
        return await self._inner.complete(self._pin(request))

    async def complete_structured[T: BaseModel](
        self, request: LLMRequest, schema: type[T]
    ) -> StructuredResponse[T]:
        return await self._inner.complete_structured(self._pin(request), schema)

    def stream(self, request: LLMRequest) -> AsyncIterator[StreamChunk]:
        return self._inner.stream(self._pin(request))


class FactoryProviderResolver:
    """A resolver over one provider factory (the process's own provider, or a mock in tests): it
    ignores the organization and accepts every model of the one provider name it knows, which it
    assumes can do everything. Used where no organization settings exist (tests, a worker started
    without a database layer)."""

    def __init__(self, factory: Callable[[], LLMProvider] | None, *, name: str = "openai") -> None:
        self._factory = factory
        self._name = name

    def resolve_llm_provider(
        self,
        organization_id: uuid.UUID,
        requested: RequestedProvider | None = None,
        *,
        needs: Iterable[Capability] = (),
    ) -> ResolvedProvider:
        if self._factory is None:
            raise LLMConfigurationError("No LLM provider is configured")
        requested = requested or RequestedProvider()
        if requested.provider and requested.provider.casefold() != self._name:
            raise LLMConfigurationError(f"Provider {requested.provider!r} is not configured")
        return ResolvedProvider(
            provider=self._factory(),
            provider_type=ProviderType.OPENAI,
            provider_name=self._name,
            model=requested.model,
            capabilities=ModelCapabilities(tool_calling=True, json_output=True, schema_output=True),
            source="environment",
        )
