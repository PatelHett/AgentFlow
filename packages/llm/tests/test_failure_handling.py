"""Seam 2: timeouts, rate limits, 5xx retries with backoff, invalid/malformed responses."""

import httpx
import pytest
from harness import OpenAIHarness

from agentflow_llm import (
    LLMClientError,
    LLMInvalidResponseError,
    LLMRateLimitError,
    LLMRequest,
    LLMServerError,
    LLMTimeoutError,
    Message,
)

pytestmark = pytest.mark.anyio

# Default policy under test: 2 retries (3 attempts), base delay 0.5s, doubling.


def request() -> LLMRequest:
    return LLMRequest(messages=[Message(role="user", content="hi")], correlation_id="req-fail")


def error_response(status: int) -> httpx.Response:
    return httpx.Response(status, json={"error": {"message": "boom", "type": "x", "code": None}})


def timeout(_request: httpx.Request) -> httpx.Response:
    raise httpx.ReadTimeout("timed out")


async def test_rate_limit_is_retried_with_backoff_then_succeeds() -> None:
    harness = OpenAIHarness()
    harness.enqueue_response(lambda _r: error_response(429))
    harness.respond_with("finally")

    response = await harness.provider.complete(request())

    assert response.content == "finally"
    assert len(harness.requests) == 2
    assert harness.sleeps == [0.5]


async def test_server_errors_are_retried_with_exponential_backoff() -> None:
    harness = OpenAIHarness()
    harness.enqueue_response(lambda _r: error_response(500))
    harness.enqueue_response(lambda _r: error_response(502))
    harness.respond_with("recovered")

    response = await harness.provider.complete(request())

    assert response.content == "recovered"
    assert harness.sleeps == [0.5, 1.0]


async def test_persistent_server_error_gives_up_after_the_retry_budget() -> None:
    harness = OpenAIHarness()
    for _ in range(3):
        harness.enqueue_response(lambda _r: error_response(503))

    with pytest.raises(LLMServerError) as caught:
        await harness.provider.complete(request())

    assert len(harness.requests) == 3
    assert caught.value.correlation_id == "req-fail"


async def test_persistent_rate_limit_raises_a_typed_error() -> None:
    harness = OpenAIHarness()
    for _ in range(3):
        harness.enqueue_response(lambda _r: error_response(429))

    with pytest.raises(LLMRateLimitError):
        await harness.provider.complete(request())


async def test_timeouts_are_retried_then_raise_a_typed_error() -> None:
    harness = OpenAIHarness()
    for _ in range(3):
        harness.enqueue_response(timeout)

    with pytest.raises(LLMTimeoutError):
        await harness.provider.complete(request())

    assert len(harness.requests) == 3


@pytest.mark.parametrize("status", [400, 401, 403, 404, 422])
async def test_client_errors_are_not_retried(status: int) -> None:
    harness = OpenAIHarness()
    harness.enqueue_response(lambda _r: error_response(status))

    with pytest.raises(LLMClientError) as caught:
        await harness.provider.complete(request())

    assert len(harness.requests) == 1
    assert harness.sleeps == []
    assert caught.value.status_code == status


async def test_non_json_success_body_is_an_invalid_response() -> None:
    harness = OpenAIHarness()
    harness.enqueue_response(lambda _r: httpx.Response(200, content=b"<html>gateway</html>"))

    with pytest.raises(LLMInvalidResponseError) as caught:
        await harness.provider.complete(request())

    assert caught.value.correlation_id == "req-fail"


@pytest.mark.parametrize(
    "body",
    [
        {"id": "x", "object": "chat.completion", "created": 0, "model": "m", "choices": []},
        {
            "id": "x",
            "object": "chat.completion",
            "created": 0,
            "model": "m",
            "choices": [
                {
                    "index": 0,
                    "message": {"role": "assistant", "content": None},
                    "finish_reason": "stop",
                }
            ],
        },
    ],
)
async def test_response_without_content_is_an_invalid_response(body: dict[str, object]) -> None:
    harness = OpenAIHarness()
    harness.enqueue_response(lambda _r: httpx.Response(200, json=body))

    with pytest.raises(LLMInvalidResponseError):
        await harness.provider.complete(request())


async def test_streaming_start_is_retried_on_rate_limit() -> None:
    harness = OpenAIHarness()
    harness.enqueue_response(lambda _r: error_response(429))
    harness.stream_with(["ok"])

    chunks = [c async for c in harness.provider.stream(request())]

    assert "ok" in [c.delta for c in chunks]
    assert harness.sleeps == [0.5]


async def test_api_key_is_sent_upstream_but_never_appears_in_errors_or_reprs() -> None:
    harness = OpenAIHarness()
    harness.enqueue_response(lambda _r: error_response(401))

    with pytest.raises(LLMClientError) as caught:
        await harness.provider.complete(request())

    assert harness.requests[0].headers["authorization"] == "Bearer sk-test-secret"
    assert "sk-test-secret" not in str(caught.value)
    assert "sk-test-secret" not in repr(harness.provider)
    assert "sk-test-secret" not in repr(harness.settings)
