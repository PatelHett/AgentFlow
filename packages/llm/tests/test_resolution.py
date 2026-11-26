"""Provider resolution (ADR-023): Agent config, then organization default, then environment; and
model capability flags with a typed error when a needed capability is missing."""

import json
import uuid
from collections.abc import Sequence

import httpx
import pytest
from harness import completion_body

from agentflow_llm import (
    Capability,
    LayeredProviderResolver,
    LLMCapabilityError,
    LLMConfigurationError,
    LLMRequest,
    Message,
    OpenAISettings,
    ProviderSpec,
    ProviderType,
    RequestedProvider,
)

pytestmark = pytest.mark.anyio

ORG = uuid.uuid4()


class FakeOrgSource:
    def __init__(self, *specs: ProviderSpec) -> None:
        self.specs = list(specs)
        self.asked: list[uuid.UUID] = []

    def enabled_providers(self, organization_id: uuid.UUID) -> Sequence[ProviderSpec]:
        self.asked.append(organization_id)
        return self.specs


def groq(
    name: str = "Groq", *, default: bool = False, model: str = "llama-3.3-70b-versatile"
) -> ProviderSpec:
    return ProviderSpec(
        type=ProviderType.OPENAI_COMPATIBLE,
        name=name,
        base_url="https://api.groq.com/openai/v1",
        default_model=model,
        api_key="gsk-org-secret",  # type: ignore[arg-type]
        is_default=default,
    )


def env_settings(**kw: object) -> OpenAISettings:
    return OpenAISettings(_env_file=None, **kw)  # type: ignore[arg-type]


def resolver(
    *specs: ProviderSpec, handler: object = None, **env: object
) -> tuple[LayeredProviderResolver, list[httpx.Request]]:
    seen: list[httpx.Request] = []

    def respond(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json=completion_body("ok", 1, 1, model="m"))

    client = httpx.AsyncClient(transport=httpx.MockTransport(respond))
    return (
        LayeredProviderResolver(FakeOrgSource(*specs), env_settings(**env), http_client=client),
        seen,
    )


async def ask(resolved_provider: object) -> None:
    await resolved_provider.complete(  # type: ignore[attr-defined]
        LLMRequest(messages=[Message(role="user", content="hi")])
    )


def test_agent_config_beats_organization_default_beats_environment() -> None:
    res, _ = resolver(
        groq("Groq", default=True),
        groq("Backup"),
        openai_api_key="sk-env",
    )

    agent = res.resolve_llm_provider(ORG, RequestedProvider(provider="Backup", model="m-1"))
    org_default = res.resolve_llm_provider(ORG, None)
    assert (agent.source, agent.provider_name, agent.model) == ("agent", "Backup", "m-1")
    assert (org_default.source, org_default.provider_name) == ("organization", "Groq")

    env_only, _ = resolver(openai_api_key="sk-env")
    env = env_only.resolve_llm_provider(ORG, None)
    assert (env.source, env.provider_type) == ("environment", ProviderType.OPENAI)


def test_a_requested_model_overrides_the_default_model_of_the_resolved_provider() -> None:
    res, _ = resolver(groq(default=True))

    resolved = res.resolve_llm_provider(ORG, RequestedProvider(model="llama-3.1-8b-instant"))

    assert resolved.provider_name == "Groq"
    assert resolved.model == "llama-3.1-8b-instant"


async def test_the_organization_default_is_really_called_with_its_url_and_key() -> None:
    res, seen = resolver(groq(default=True))

    resolved = res.resolve_llm_provider(ORG, None)
    await ask(resolved.provider)

    assert str(seen[0].url) == "https://api.groq.com/openai/v1/chat/completions"
    assert seen[0].headers["authorization"] == "Bearer gsk-org-secret"
    assert json.loads(seen[0].content)["model"] == "llama-3.3-70b-versatile"


def test_environment_without_a_key_is_a_configuration_error() -> None:
    res, _ = resolver()

    with pytest.raises(LLMConfigurationError, match="openai"):
        res.resolve_llm_provider(ORG, None)


def test_an_unknown_requested_provider_is_a_configuration_error() -> None:
    res, _ = resolver(groq(default=True))

    with pytest.raises(LLMConfigurationError, match="Nope"):
        res.resolve_llm_provider(ORG, RequestedProvider(provider="Nope"))


def test_the_environment_can_select_ollama_or_mock() -> None:
    ollama, _ = resolver(llm_provider="ollama")
    mock, _ = resolver(llm_provider="mock")

    assert ollama.resolve_llm_provider(ORG, None).provider_type is ProviderType.OLLAMA
    assert mock.resolve_llm_provider(ORG, None).provider_type is ProviderType.MOCK


def test_a_tool_using_agent_needs_tool_calling_and_the_error_is_typed() -> None:
    res, _ = resolver(groq(default=True, model="deepseek-r1-distill"), openai_api_key="sk")

    with pytest.raises(LLMCapabilityError) as caught:
        res.resolve_llm_provider(ORG, None, needs=[Capability.TOOL_CALLING])

    assert caught.value.missing == ("tool_calling",)
    assert caught.value.model == "deepseek-r1-distill"
    ok = res.resolve_llm_provider(
        ORG, RequestedProvider(model="llama-3.3-70b-versatile"), needs=[Capability.TOOL_CALLING]
    )
    assert ok.capabilities.tool_calling is True


def test_unknown_models_have_no_capabilities_until_registered() -> None:
    res, _ = resolver(groq(default=True, model="brand-new-model"))

    resolved = res.resolve_llm_provider(ORG, None)

    assert not resolved.capabilities.tool_calling
    assert not resolved.capabilities.json_output
    with pytest.raises(LLMCapabilityError) as caught:
        res.resolve_llm_provider(ORG, None, needs=[Capability.JSON_OUTPUT])
    assert caught.value.missing == ("json_output",)
