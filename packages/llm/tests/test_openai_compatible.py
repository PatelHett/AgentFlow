"""OpenAI-compatible provider (ADR-023 owner extension): configurable base URL, model and headers,
JSON mode with validation and one retry, streaming, retries, normalised errors, key secrecy."""

import json
from decimal import Decimal

import httpx
import pytest
from harness import CompatHarness
from pydantic import BaseModel

from agentflow_llm import (
    LLMClientError,
    LLMConfigurationError,
    LLMRateLimitError,
    LLMRequest,
    LLMServerError,
    LLMStructuredOutputError,
    LLMTimeoutError,
    Message,
    OpenAICompatibleConfig,
    OpenAICompatibleProvider,
)

pytestmark = pytest.mark.anyio

SECRET = "gsk-test-secret"


class Ticket(BaseModel):
    title: str
    priority: int


def request(**kw: object) -> LLMRequest:
    return LLMRequest(messages=[Message(role="user", content="hi")], correlation_id="req-1", **kw)  # type: ignore[arg-type]


def error_response(status: int) -> httpx.Response:
    return httpx.Response(status, json={"error": {"message": f"bad key {SECRET}"}})


async def test_posts_to_the_configured_base_url_with_key_model_and_extra_headers() -> None:
    harness = CompatHarness(extra_headers={"HTTP-Referer": "https://agentflow.local"})
    harness.respond_with("ok")

    await harness.provider.complete(request(model="llama-3.3-70b-versatile"))

    sent = harness.requests[0]
    assert str(sent.url) == "https://router.example/v1/chat/completions"
    assert sent.headers["authorization"] == f"Bearer {SECRET}"
    assert sent.headers["http-referer"] == "https://agentflow.local"
    assert json.loads(sent.content)["model"] == "llama-3.3-70b-versatile"


async def test_json_mode_sends_the_schema_in_an_instruction() -> None:
    harness = CompatHarness()
    harness.respond_with(json.dumps({"title": "t", "priority": 1}))

    await harness.provider.complete_structured(request(), Ticket)

    sent = json.loads(harness.requests[0].content)
    assert sent["response_format"] == {"type": "json_object"}
    assert "priority" in sent["messages"][0]["content"]


async def test_schema_mode_sends_a_json_schema_response_format() -> None:
    harness = CompatHarness(structured_mode="json_schema")
    harness.respond_with(json.dumps({"title": "t", "priority": 1}))

    await harness.provider.complete_structured(request(), Ticket)

    sent = json.loads(harness.requests[0].content)
    assert sent["response_format"]["type"] == "json_schema"
    assert sent["response_format"]["json_schema"]["name"] == "Ticket"


async def test_invalid_structured_output_is_retried_once_with_the_validation_error() -> None:
    harness = CompatHarness()
    harness.respond_with("not json at all SECRET-RAW", prompt_tokens=10, completion_tokens=2)
    harness.respond_with(
        json.dumps({"title": "Fix", "priority": 2}), prompt_tokens=20, completion_tokens=4
    )

    result = await harness.provider.complete_structured(request(), Ticket)

    assert result.data == Ticket(title="Fix", priority=2)
    assert len(harness.requests) == 2
    retry_messages = json.loads(harness.requests[1].content)["messages"]
    assert "not valid" in retry_messages[-1]["content"]
    assert "SECRET-RAW" not in json.dumps(retry_messages)  # raw output is not fed back
    assert result.response.usage.prompt_tokens == 30  # both attempts are accounted
    assert result.response.usage.completion_tokens == 6


async def test_structured_output_gives_up_after_one_retry() -> None:
    harness = CompatHarness()
    harness.respond_with("nope")
    harness.respond_with("still nope")

    with pytest.raises(LLMStructuredOutputError):
        await harness.provider.complete_structured(request(), Ticket)

    assert len(harness.requests) == 2


async def test_free_router_models_cost_nothing_and_unknown_models_have_no_price() -> None:
    harness = CompatHarness()
    harness.respond_with("ok", model="meta-llama/llama-3.3-70b-instruct:free")  # type: ignore[call-arg]
    harness.respond_with("ok", model="some-future-model")  # type: ignore[call-arg]

    free = await harness.provider.complete(request())
    unknown = await harness.provider.complete(request())

    assert free.usage.estimated_cost_usd == Decimal(0)
    assert unknown.usage.estimated_cost_usd is None


async def test_rate_limits_and_server_errors_are_retried_then_typed() -> None:
    harness = CompatHarness()
    harness.enqueue_response(lambda _r: error_response(429))
    harness.enqueue_response(lambda _r: error_response(503))
    harness.respond_with("recovered")

    assert (await harness.provider.complete(request())).content == "recovered"
    assert harness.sleeps == [0.5, 1.0]

    for _ in range(3):
        harness.enqueue_response(lambda _r: error_response(429))
    with pytest.raises(LLMRateLimitError):
        await harness.provider.complete(request())

    for _ in range(3):
        harness.enqueue_response(lambda _r: error_response(500))
    with pytest.raises(LLMServerError):
        await harness.provider.complete(request())


async def test_timeouts_and_connection_failures_are_normalised() -> None:
    def timeout(_r: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("slow")

    def refused(_r: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused")

    harness = CompatHarness()
    for _ in range(3):
        harness.enqueue_response(timeout)
    with pytest.raises(LLMTimeoutError):
        await harness.provider.complete(request())
    for _ in range(3):
        harness.enqueue_response(refused)
    with pytest.raises(LLMServerError):
        await harness.provider.complete(request())


@pytest.mark.parametrize("status", [400, 401, 403, 404])
async def test_client_errors_are_not_retried(status: int) -> None:
    harness = CompatHarness()
    harness.enqueue_response(lambda _r: error_response(status))

    with pytest.raises(LLMClientError) as caught:
        await harness.provider.complete(request())

    assert caught.value.status_code == status
    assert len(harness.requests) == 1


async def test_stream_open_is_retried_and_stream_failures_are_typed() -> None:
    harness = CompatHarness()
    harness.enqueue_response(lambda _r: error_response(429))
    harness.stream_with(["a", "b"])

    chunks = [c async for c in harness.provider.stream(request())]

    assert [c.delta for c in chunks if c.delta] == ["a", "b"]
    assert harness.sleeps == [0.5]


async def test_the_api_key_never_appears_in_errors_reprs_or_dumps() -> None:
    harness = CompatHarness(extra_headers={"X-Org": "acme"})
    harness.enqueue_response(lambda _r: error_response(401))

    with pytest.raises(LLMClientError) as caught:
        await harness.provider.complete(request())

    for text in (
        str(caught.value),
        repr(caught.value),
        repr(harness.provider),
        repr(harness.config),
        str(harness.config),
        harness.config.model_dump_json(),
    ):
        assert SECRET not in text


def test_a_base_url_without_a_scheme_is_a_configuration_error() -> None:
    with pytest.raises(LLMConfigurationError):
        OpenAICompatibleProvider(OpenAICompatibleConfig(base_url="api.groq.com", default_model="m"))
