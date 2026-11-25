"""Seam 2: tool authorization, audit and per-tool timeouts through the injected gateway."""

import asyncio
from typing import Any

import pytest
from agent_support import FINAL_OK, SummaryOutput, make_agent, tool_call

from agentflow_agents import (
    AgentToolError,
    AgentToolPermissionError,
    AgentToolTimeoutError,
    FakeToolGateway,
)
from agentflow_llm import MockProvider

pytestmark = pytest.mark.anyio


async def search(arguments: dict[str, Any]) -> dict[str, Any]:
    return {"hits": [arguments["q"]]}


async def test_registered_allowed_tool_is_invoked_audited_and_result_fed_back() -> None:
    provider = MockProvider()
    provider.enqueue(tool_call("search", '{"q": "agents"}'))
    provider.enqueue(FINAL_OK)
    gateway = FakeToolGateway()
    gateway.register("search", search)
    agent = make_agent(provider, gateway=gateway, allowed_tools=["search"])

    result = await agent.run({"text": "x"})

    assert result.output == SummaryOutput(summary="done", score=3)
    assert [(r.call.tool, r.outcome) for r in gateway.audit_log] == [("search", "succeeded")]
    assert gateway.audit_log[0].call.arguments == {"q": "agents"}
    assert result.tool_calls == gateway.audit_log
    second_prompt = " ".join(m.content for m in provider.requests[1].messages)
    assert "agents" in second_prompt  # the tool result reached the model


async def test_tool_outside_the_agents_allowed_list_is_blocked_and_audited() -> None:
    provider = MockProvider()
    provider.enqueue(tool_call("search", '{"q": "x"}'))
    gateway = FakeToolGateway()
    gateway.register("search", search)
    agent = make_agent(provider, gateway=gateway, allowed_tools=[])

    with pytest.raises(AgentToolPermissionError) as info:
        await agent.run({"text": "x"})

    assert info.value.tool == "search"
    assert gateway.invocations == []  # never reached the tool
    assert [(r.call.tool, r.outcome) for r in gateway.audit_log] == [("search", "denied")]
    assert info.value.state is not None
    assert info.value.state.tool_calls == gateway.audit_log


async def test_gateway_authorization_denial_blocks_the_call_and_is_audited() -> None:
    provider = MockProvider()
    provider.enqueue(tool_call("search", '{"q": "x"}'))
    gateway = FakeToolGateway()
    gateway.register("search", search)
    gateway.deny("search", reason="tenant policy")
    agent = make_agent(provider, gateway=gateway, allowed_tools=["search"])

    with pytest.raises(AgentToolPermissionError):
        await agent.run({"text": "x"})

    assert gateway.invocations == []
    assert [(r.outcome, r.reason) for r in gateway.audit_log] == [("denied", "tenant policy")]


async def test_unregistered_tool_cannot_be_called() -> None:
    provider = MockProvider()
    provider.enqueue(tool_call("ghost"))
    gateway = FakeToolGateway()
    agent = make_agent(provider, gateway=gateway, allowed_tools=["ghost"])

    with pytest.raises(AgentToolPermissionError):
        await agent.run({"text": "x"})

    assert [r.outcome for r in gateway.audit_log] == ["denied"]


async def test_tool_exceeding_its_timeout_is_cut_off_and_audited() -> None:
    async def slow(arguments: dict[str, Any]) -> dict[str, Any]:
        await asyncio.sleep(5)
        return {}

    provider = MockProvider()
    provider.enqueue(tool_call("slow"))
    gateway = FakeToolGateway()
    gateway.register("slow", slow)
    agent = make_agent(provider, gateway=gateway, allowed_tools=["slow"], tool_timeout_seconds=0.05)

    with pytest.raises(AgentToolTimeoutError) as info:
        await agent.run({"text": "x"})

    assert info.value.tool == "slow"
    assert [r.outcome for r in gateway.audit_log] == ["timed_out"]


async def test_failing_tool_is_audited_and_raises_a_typed_error() -> None:
    async def broken(arguments: dict[str, Any]) -> dict[str, Any]:
        raise RuntimeError("boom")

    provider = MockProvider()
    provider.enqueue(tool_call("broken"))
    gateway = FakeToolGateway()
    gateway.register("broken", broken)
    agent = make_agent(provider, gateway=gateway, allowed_tools=["broken"])

    with pytest.raises(AgentToolError):
        await agent.run({"text": "x"})

    assert [r.outcome for r in gateway.audit_log] == ["failed"]
