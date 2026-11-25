"""Seam 4: token counts, estimated cost and correlation IDs per request."""

from decimal import Decimal

import pytest
from harness import Harness, OpenAIHarness

from agentflow_llm import LLMRequest, Message

pytestmark = pytest.mark.anyio


def request(correlation_id: str | None = None, model: str | None = None) -> LLMRequest:
    return LLMRequest(
        messages=[Message(role="user", content="hi")],
        correlation_id=correlation_id,
        model=model,
    )


async def test_usage_reports_token_counts(harness: Harness) -> None:
    harness.respond_with("ok", prompt_tokens=11, completion_tokens=5)

    response = await harness.provider.complete(request())

    assert response.usage.prompt_tokens == 11
    assert response.usage.completion_tokens == 5
    assert response.usage.total_tokens == 16


async def test_caller_supplied_correlation_id_is_echoed(harness: Harness) -> None:
    harness.respond_with("ok")

    response = await harness.provider.complete(request(correlation_id="req-abc-123"))

    assert response.correlation_id == "req-abc-123"


async def test_correlation_id_is_generated_and_unique_when_omitted(harness: Harness) -> None:
    harness.respond_with("a")
    harness.respond_with("b")

    first = await harness.provider.complete(request())
    second = await harness.provider.complete(request())

    assert first.correlation_id
    assert first.correlation_id != second.correlation_id


async def test_openai_sends_the_correlation_id_upstream() -> None:
    harness = OpenAIHarness()
    harness.respond_with("ok")

    await harness.provider.complete(request(correlation_id="req-xyz"))

    assert harness.requests[0].headers["x-request-id"] == "req-xyz"


async def test_openai_cost_is_estimated_from_the_model_price_table() -> None:
    # gpt-4o-mini list price: $0.15 per 1M input tokens, $0.60 per 1M output tokens.
    # 1000 * 0.15/1M + 500 * 0.60/1M = 0.00015 + 0.00030 = 0.00045
    harness = OpenAIHarness()
    harness.respond_with("ok", prompt_tokens=1000, completion_tokens=500)

    response = await harness.provider.complete(request())

    assert response.usage.estimated_cost_usd == Decimal("0.00045")


async def test_cost_is_unknown_for_a_model_without_a_price() -> None:
    harness = OpenAIHarness()
    harness.respond_with("ok", prompt_tokens=1000, completion_tokens=500, model="some-future-model")

    response = await harness.provider.complete(request())

    assert response.usage.estimated_cost_usd is None
