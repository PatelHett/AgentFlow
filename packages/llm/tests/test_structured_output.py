"""Seam 3: output is validated against a caller-supplied schema; bad output raises a typed error."""

import json

import pytest
from harness import Harness, OpenAIHarness
from pydantic import BaseModel

from agentflow_llm import LLMRequest, LLMStructuredOutputError, Message

pytestmark = pytest.mark.anyio


class Ticket(BaseModel):
    title: str
    priority: int


def request() -> LLMRequest:
    return LLMRequest(
        messages=[Message(role="user", content="Make a ticket")], correlation_id="req-1"
    )


async def test_valid_json_is_returned_as_a_validated_model(harness: Harness) -> None:
    harness.respond_with(json.dumps({"title": "Fix login", "priority": 2}))

    result = await harness.provider.complete_structured(request(), Ticket)

    assert result.data == Ticket(title="Fix login", priority=2)
    assert result.response.usage.total_tokens == 10
    assert result.response.correlation_id == "req-1"


@pytest.mark.parametrize(
    "bad_output",
    [
        "this is not json",
        '{"title": "Fix login"}',  # missing required field
        '{"title": "Fix login", "priority": "high"}',  # wrong type
        '["title", "priority"]',  # wrong shape
    ],
)
async def test_invalid_output_raises_a_typed_error(harness: Harness, bad_output: str) -> None:
    harness.respond_with(bad_output)
    for _ in range(2):  # providers that re-ask (once or twice) see the same bad answer again
        harness.respond_with(bad_output)

    with pytest.raises(LLMStructuredOutputError) as caught:
        await harness.provider.complete_structured(request(), Ticket)

    assert caught.value.correlation_id == "req-1"
    assert caught.value.raw_output == bad_output


async def test_openai_asks_the_model_for_the_callers_json_schema() -> None:
    harness = OpenAIHarness()
    harness.respond_with(json.dumps({"title": "t", "priority": 1}))

    await harness.provider.complete_structured(request(), Ticket)

    sent = json.loads(harness.requests[0].content)
    assert sent["response_format"]["type"] == "json_schema"
    assert sent["response_format"]["json_schema"]["name"] == "Ticket"
    assert set(sent["response_format"]["json_schema"]["schema"]["properties"]) == {
        "title",
        "priority",
    }
