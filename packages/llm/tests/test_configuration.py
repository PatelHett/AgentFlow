"""Configuration: model selection, env-based settings, key handling, and mock scripting."""

import json

import httpx
import pytest
from harness import OpenAIHarness

from agentflow_llm import (
    LLMConfigurationError,
    LLMRateLimitError,
    LLMRequest,
    Message,
    MockProvider,
    OpenAIProvider,
    OpenAISettings,
)

pytestmark = pytest.mark.anyio


def request(model: str | None = None) -> LLMRequest:
    return LLMRequest(messages=[Message(role="user", content="hi")], model=model)


async def test_default_model_comes_from_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AGENTFLOW_LLM_MODEL", "gpt-4o")
    harness = OpenAIHarness()
    harness.respond_with("ok")
    provider = OpenAIProvider(
        OpenAISettings(_env_file=None, openai_api_key="sk-x"),
        http_client=httpx.AsyncClient(transport=httpx.MockTransport(harness._handle)),
    )

    await provider.complete(request())

    assert json.loads(harness.requests[0].content)["model"] == "gpt-4o"


async def test_request_model_overrides_the_default() -> None:
    harness = OpenAIHarness()
    harness.respond_with("ok")

    await harness.provider.complete(request(model="gpt-4o"))

    assert json.loads(harness.requests[0].content)["model"] == "gpt-4o"


def test_settings_use_the_agentflow_prefix(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AGENTFLOW_OPENAI_API_KEY", "sk-from-env")
    monkeypatch.setenv("AGENTFLOW_LLM_TIMEOUT_SECONDS", "12.5")
    monkeypatch.setenv("AGENTFLOW_LLM_MAX_RETRIES", "4")

    settings = OpenAISettings(_env_file=None)

    assert settings.openai_api_key is not None
    assert settings.openai_api_key.get_secret_value() == "sk-from-env"
    assert settings.llm_timeout_seconds == 12.5
    assert settings.llm_max_retries == 4
    assert "sk-from-env" not in repr(settings)
    assert "sk-from-env" not in str(settings)


def test_missing_api_key_fails_fast_with_a_typed_error(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("AGENTFLOW_OPENAI_API_KEY", raising=False)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)

    with pytest.raises(LLMConfigurationError, match="AGENTFLOW_OPENAI_API_KEY"):
        OpenAIProvider(OpenAISettings(_env_file=None))


async def test_mock_provider_can_script_failures_and_records_requests() -> None:
    mock = MockProvider()
    mock.enqueue_error(LLMRateLimitError("slow down"))
    mock.enqueue("fine")

    with pytest.raises(LLMRateLimitError):
        await mock.complete(request())
    assert (await mock.complete(request())).content == "fine"
    assert len(mock.requests) == 2
