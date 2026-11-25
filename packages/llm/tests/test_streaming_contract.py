"""Streaming part of the provider contract (runs against mock and OpenAI)."""

import pytest
from harness import Harness

from agentflow_llm import LLMRequest, Message, StreamChunk

pytestmark = pytest.mark.anyio


def request(correlation_id: str | None = None) -> LLMRequest:
    return LLMRequest(
        messages=[Message(role="user", content="Say hello")], correlation_id=correlation_id
    )


async def collect(harness: Harness, req: LLMRequest) -> list[StreamChunk]:
    return [chunk async for chunk in harness.provider.stream(req)]


async def test_stream_yields_text_deltas_in_order(harness: Harness) -> None:
    harness.stream_with(["Hel", "lo ", "world"])

    chunks = await collect(harness, request())

    assert [c.delta for c in chunks if c.delta] == ["Hel", "lo ", "world"]


async def test_stream_ends_with_usage_and_only_then(harness: Harness) -> None:
    harness.stream_with(["a", "b"], prompt_tokens=12, completion_tokens=4)

    chunks = await collect(harness, request())

    with_usage = [c for c in chunks if c.usage is not None]
    assert len(with_usage) == 1
    assert chunks[-1] is with_usage[0]
    assert with_usage[0].usage is not None
    assert with_usage[0].usage.total_tokens == 16


async def test_every_chunk_carries_the_correlation_id(harness: Harness) -> None:
    harness.stream_with(["a", "b"])

    chunks = await collect(harness, request(correlation_id="req-stream"))

    assert {c.correlation_id for c in chunks} == {"req-stream"}
