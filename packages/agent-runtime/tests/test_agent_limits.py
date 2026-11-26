"""ADR-020: the Agent-level limits (max tool calls, max retries) at run time."""

from typing import Any

import pytest
from agent_support import FINAL_OK, make_agent, tool_call

from agentflow_agents import (
    AgentInvalidOutputError,
    AgentMaxToolCallsError,
    AgentProviderError,
    FakeToolGateway,
)
from agentflow_llm import LLMClientError, LLMServerError, MockProvider

pytestmark = pytest.mark.anyio


def _gateway() -> tuple[FakeToolGateway, list[dict[str, Any]]]:
    seen: list[dict[str, Any]] = []

    async def noop(arguments: dict[str, Any]) -> dict[str, Any]:
        seen.append(arguments)
        return {}

    gateway = FakeToolGateway()
    gateway.register("noop", noop)
    return gateway, seen


async def test_a_run_that_exceeds_max_tool_calls_fails_with_the_calls_made() -> None:
    provider = MockProvider()
    for _ in range(5):
        provider.enqueue(tool_call("noop"))
    gateway, seen = _gateway()
    agent = make_agent(
        provider, gateway=gateway, allowed_tools=["noop"], max_iterations=10, max_tool_calls=2
    )

    with pytest.raises(AgentMaxToolCallsError) as info:
        await agent.run({"text": "x"})

    assert len(seen) == 2  # the third call never ran
    assert info.value.state is not None
    assert len(info.value.state.tool_calls) == 2


async def test_malformed_output_is_retried_up_to_max_retries() -> None:
    provider = MockProvider()
    provider.enqueue("not json at all")
    provider.enqueue(FINAL_OK)

    result = await make_agent(provider, max_retries=1).run({"text": "x"})

    assert result.output.summary == "done"
    assert len(provider.requests) == 2


async def test_malformed_output_beyond_max_retries_is_a_typed_failure() -> None:
    provider = MockProvider()
    for _ in range(3):
        provider.enqueue("not json at all")

    with pytest.raises(AgentInvalidOutputError):
        await make_agent(provider, max_retries=1).run({"text": "x"})

    assert len(provider.requests) == 2  # one try plus one retry


async def test_transient_provider_errors_are_retried_but_client_errors_are_not() -> None:
    flaky = MockProvider()
    flaky.enqueue_error(LLMServerError("down"))
    flaky.enqueue(FINAL_OK)
    assert (await make_agent(flaky, max_retries=2).run({"text": "x"})).output.score == 3

    broken = MockProvider()
    broken.enqueue_error(LLMClientError("bad", status_code=400))
    broken.enqueue(FINAL_OK)
    with pytest.raises(AgentProviderError):
        await make_agent(broken, max_retries=2).run({"text": "x"})
    assert len(broken.requests) == 1


async def test_a_retry_never_repeats_a_tool_call() -> None:
    provider = MockProvider()
    provider.enqueue(tool_call("noop"))
    provider.enqueue("garbage")  # malformed after the tool ran
    provider.enqueue(FINAL_OK)
    gateway, seen = _gateway()
    agent = make_agent(provider, gateway=gateway, allowed_tools=["noop"], max_retries=2)

    await agent.run({"text": "x"})

    assert len(seen) == 1
