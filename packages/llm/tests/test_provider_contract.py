"""ONE contract suite, run against every provider (mock and OpenAI)."""

import pytest
from harness import Harness

from agentflow_llm import LLMRequest, Message

pytestmark = pytest.mark.anyio


def hello_request() -> LLMRequest:
    return LLMRequest(messages=[Message(role="user", content="Say hello")])


async def test_complete_returns_the_model_text(harness: Harness) -> None:
    harness.respond_with("Hello there")

    response = await harness.provider.complete(hello_request())

    assert response.content == "Hello there"
