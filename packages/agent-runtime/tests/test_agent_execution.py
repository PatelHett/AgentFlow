"""Seam 1: agent execution end to end with the mock provider."""

import pytest
from agent_support import FINAL_OK, SummaryInput, SummaryOutput, make_agent

from agentflow_agents import AgentInputError, AgentRunResult, MockAgent
from agentflow_llm import MockProvider

pytestmark = pytest.mark.anyio


async def test_successful_run_returns_validated_structured_output() -> None:
    provider = MockProvider()
    provider.enqueue(FINAL_OK, prompt_tokens=10, completion_tokens=4)
    agent = make_agent(provider)

    result = await agent.run({"text": "AgentFlow runs agents."})

    assert result.status == "succeeded"
    assert result.output == SummaryOutput(summary="done", score=3)
    assert result.iterations == 1


async def test_prompts_input_and_allowed_tools_reach_the_model() -> None:
    provider = MockProvider()
    provider.enqueue(FINAL_OK)
    agent = make_agent(provider, allowed_tools=["search"])

    await agent.run({"text": "hello world"})

    prompt = " ".join(m.content for m in provider.requests[0].messages)
    assert "You are a careful summarizer." in prompt
    assert "Summarize the text." in prompt
    assert "hello world" in prompt
    assert "search" in prompt


async def test_malformed_input_is_rejected_before_any_model_call() -> None:
    provider = MockProvider()
    agent = make_agent(provider)

    with pytest.raises(AgentInputError):
        await agent.run({"text": 42})

    assert provider.requests == []


async def test_mock_agent_returns_canned_output_without_a_model() -> None:
    agent = MockAgent(input_schema=SummaryInput, output=SummaryOutput(summary="canned", score=1))

    result = await agent.run({"text": "x"})

    assert result.status == "succeeded"
    assert result.output == SummaryOutput(summary="canned", score=1)
    with pytest.raises(AgentInputError):
        await agent.run({})


async def test_result_is_json_serializable_for_persistence() -> None:
    provider = MockProvider()
    provider.enqueue(FINAL_OK, prompt_tokens=1, completion_tokens=1)
    result = await make_agent(provider).run({"text": "x"})

    restored = AgentRunResult[SummaryOutput].model_validate_json(result.model_dump_json())

    assert restored.output == result.output
    assert restored.usage == result.usage
