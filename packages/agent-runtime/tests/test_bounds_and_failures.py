"""Seam 3: bounds and failure handling always end in typed errors, never an infinite loop."""

import asyncio
from typing import Any

import pytest
from agent_support import FINAL_OK, make_agent, tool_call

from agentflow_agents import (
    AgentError,
    AgentInvalidOutputError,
    AgentMaxIterationsError,
    AgentProviderError,
    AgentTimeoutError,
    FakeToolGateway,
)
from agentflow_llm import LLMClientError, LLMServerError, MockProvider

pytestmark = pytest.mark.anyio


async def noop(arguments: dict[str, Any]) -> dict[str, Any]:
    return {}


async def test_model_that_never_finishes_stops_at_max_iterations() -> None:
    provider = MockProvider()
    for _ in range(10):
        provider.enqueue(tool_call("noop"))
    gateway = FakeToolGateway()
    gateway.register("noop", noop)
    agent = make_agent(provider, gateway=gateway, allowed_tools=["noop"], max_iterations=3)

    with pytest.raises(AgentMaxIterationsError) as info:
        await agent.run({"text": "x"})

    assert len(provider.requests) == 3
    assert info.value.state is not None
    assert info.value.state.iterations == 3
    assert info.value.state.status == "failed"


async def test_run_exceeding_the_overall_timeout_is_cancelled() -> None:
    async def slow(arguments: dict[str, Any]) -> dict[str, Any]:
        await asyncio.sleep(5)
        return {}

    provider = MockProvider()
    provider.enqueue(tool_call("slow"))
    gateway = FakeToolGateway()
    gateway.register("slow", slow)
    agent = make_agent(
        provider,
        gateway=gateway,
        allowed_tools=["slow"],
        timeout_seconds=0.05,
        tool_timeout_seconds=30,
    )

    with pytest.raises(AgentTimeoutError):
        await agent.run({"text": "x"})


@pytest.mark.parametrize("error", [LLMServerError("down"), LLMClientError("bad", status_code=400)])
async def test_provider_failure_becomes_a_typed_error_with_state(error: Exception) -> None:
    provider = MockProvider()
    provider.enqueue_error(error)

    with pytest.raises(AgentProviderError) as info:
        await make_agent(provider).run({"text": "x"})

    assert info.value.__cause__ is error
    assert info.value.state is not None
    assert info.value.state.error_type == "AgentProviderError"


@pytest.mark.parametrize(
    "reply",
    [
        "not json at all",
        '{"action": "final", "output": {"summary": "ok"}}',  # missing required score
        '{"action": "final", "output": {"summary": "ok", "score": "high"}}',  # wrong type
        '{"action": "final"}',  # final without output
        '{"action": "tool"}',  # tool without a name
        '{"action": "dance"}',  # unknown action
    ],
)
async def test_invalid_structured_output_is_a_typed_error(reply: str) -> None:
    provider = MockProvider()
    provider.enqueue(reply)

    with pytest.raises(AgentInvalidOutputError):
        await make_agent(provider).run({"text": "x"})


async def test_every_failure_is_an_agent_error_the_engine_can_catch() -> None:
    provider = MockProvider()
    provider.enqueue("garbage")

    with pytest.raises(AgentError):
        await make_agent(provider).run({"text": "x"})

    ok = MockProvider()
    ok.enqueue(FINAL_OK)
    assert (await make_agent(ok).run({"text": "x"})).status == "succeeded"
