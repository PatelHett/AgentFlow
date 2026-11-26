"""OllamaProvider (ADR-023) against a fake Ollama server: typed errors, retries, zero cost, and
the guarantee that nothing is ever pulled or sent beyond the configured base URL."""

import json

import httpx
import pytest
from harness import OllamaHarness
from pydantic import BaseModel

from agentflow_llm import (
    LLMModelNotFoundError,
    LLMRequest,
    LLMResourceError,
    LLMServerError,
    LLMStructuredOutputError,
    LLMTimeoutError,
    Message,
)

pytestmark = pytest.mark.anyio


class Ticket(BaseModel):
    title: str
    priority: int


def request() -> LLMRequest:
    return LLMRequest(messages=[Message(role="user", content="hi")], correlation_id="req-o")


def error(status: int, message: str) -> httpx.Response:
    return httpx.Response(status, json={"error": message})


async def test_cost_is_zero_and_tokens_come_from_the_response() -> None:
    harness = OllamaHarness()
    harness.respond_with("ok", prompt_tokens=21, completion_tokens=9)

    usage = (await harness.provider.complete(request())).usage

    assert (usage.prompt_tokens, usage.completion_tokens, usage.total_tokens) == (21, 9, 30)
    assert usage.estimated_cost_usd == 0


async def test_default_output_cap_and_model_are_sent() -> None:
    harness = OllamaHarness()
    harness.respond_with("ok")

    await harness.provider.complete(request())

    sent = json.loads(harness.requests[0].content)
    assert str(harness.requests[0].url) == "http://ollama:11434/api/chat"
    assert sent["model"] == "llama3.1:8b"
    assert sent["stream"] is False
    assert sent["options"]["num_predict"] == 2048


async def test_structured_output_uses_the_schema_format_option() -> None:
    harness = OllamaHarness()
    harness.respond_with(json.dumps({"title": "t", "priority": 1}))

    await harness.provider.complete_structured(request(), Ticket)

    sent = json.loads(harness.requests[0].content)
    assert set(sent["format"]["properties"]) == {"title", "priority"}


async def test_malformed_output_is_retried_up_to_the_configured_retries() -> None:
    harness = OllamaHarness(malformed_retries=2)
    harness.respond_with("garbage")
    harness.respond_with('{"title": "x"}')
    harness.respond_with(json.dumps({"title": "x", "priority": 3}))

    result = await harness.provider.complete_structured(request(), Ticket)

    assert result.data.priority == 3
    assert len(harness.requests) == 3
    assert "garbage" not in harness.requests[1].content.decode()  # raw output not re-sent
    assert "not valid" in harness.requests[1].content.decode()  # validation error is


async def test_malformed_output_after_all_retries_is_a_typed_error() -> None:
    harness = OllamaHarness(malformed_retries=1)
    harness.respond_with("garbage")
    harness.respond_with("more garbage")

    with pytest.raises(LLMStructuredOutputError):
        await harness.provider.complete_structured(request(), Ticket)


async def test_model_not_pulled_names_the_model_and_the_documented_command_and_pulls_nothing() -> (
    None
):
    harness = OllamaHarness()
    harness.enqueue_response(lambda _r: error(404, "model 'llama3.1:8b' not found"))

    with pytest.raises(LLMModelNotFoundError) as caught:
        await harness.provider.complete(request())

    assert "llama3.1:8b" in str(caught.value)
    assert "docker compose exec ollama ollama pull llama3.1:8b" in str(caught.value)
    assert len(harness.requests) == 1  # not retried
    assert {r.url.path for r in harness.requests} == {"/api/chat"}  # no /api/pull, ever


async def test_out_of_memory_is_a_typed_error_and_not_retried() -> None:
    harness = OllamaHarness()
    harness.enqueue_response(
        lambda _r: error(500, "model requires more system memory (9.1 GiB) than is available")
    )

    with pytest.raises(LLMResourceError):
        await harness.provider.complete(request())

    assert len(harness.requests) == 1


async def test_timeouts_are_retried_then_typed() -> None:
    def timeout(_r: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("slow")

    harness = OllamaHarness()
    for _ in range(3):
        harness.enqueue_response(timeout)

    with pytest.raises(LLMTimeoutError):
        await harness.provider.complete(request())

    assert len(harness.requests) == 3


async def test_service_not_running_is_a_retried_server_error() -> None:
    def refused(_r: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused")

    harness = OllamaHarness()
    for _ in range(3):
        harness.enqueue_response(refused)

    with pytest.raises(LLMServerError, match="local-llm"):
        await harness.provider.complete(request())

    assert harness.sleeps == [0.5, 1.0]


async def test_stream_not_pulled_is_typed_too() -> None:
    harness = OllamaHarness()
    harness.enqueue_response(lambda _r: error(404, "model 'm' not found"))

    with pytest.raises(LLMModelNotFoundError):
        [c async for c in harness.provider.stream(request())]


async def test_default_request_timeout_is_120_seconds() -> None:
    assert OllamaHarness().config.timeout_seconds == 120.0
