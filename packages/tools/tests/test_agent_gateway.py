"""Seams 2 and 4 through the agent runtime: the registry-backed ToolGateway for agentflow_agents."""

import pytest
from pydantic import BaseModel
from tool_support import ORG_A, builtin_rig, identity

from agentflow_agents import Agent, AgentConfig, AgentToolPermissionError
from agentflow_llm import MockProvider
from agentflow_tools import RegistryToolGateway

pytestmark = pytest.mark.anyio

FINAL = '{"action": "final", "output": {"answer": "done"}}'


class In(BaseModel):
    text: str


class Out(BaseModel):
    answer: str


def _agent(llm: MockProvider, gateway: RegistryToolGateway, allowed: list[str]) -> Agent[In, Out]:
    return Agent(
        config=AgentConfig(
            name="helper",
            system_prompt="You help.",
            task_prompt="Do it.",
            allowed_tools=allowed,
        ),
        provider=llm,
        gateway=gateway,
        input_schema=In,
        output_schema=Out,
    )


async def test_an_agent_runs_a_granted_tool_through_the_registry_and_it_is_audited_once() -> None:
    rig = builtin_rig()
    llm = MockProvider()
    llm.enqueue(
        '{"action": "tool", "tool": "text.transform",'
        ' "arguments": {"text": "hi", "operation": "uppercase"}}'
    )
    llm.enqueue(FINAL)
    gateway = RegistryToolGateway(rig.runner, identity(ORG_A))

    result = await _agent(llm, gateway, ["text.transform"]).run({"text": "x"})

    assert result.output == Out(answer="done")
    assert "HI" in " ".join(m.content for m in llm.requests[1].messages)  # result fed back
    [entry] = rig.audit.entries
    assert (entry.tool, entry.outcome, entry.actor) == ("text.transform", "succeeded", "agent")
    assert entry.node_id == "helper"


async def test_a_tool_the_organization_did_not_grant_is_denied_and_audited() -> None:
    rig = builtin_rig(granted={ORG_A: {"text.transform"}})
    llm = MockProvider()
    llm.enqueue(
        '{"action": "tool", "tool": "json.extract", "arguments": {"data": {"a": 1}, "path": "a"}}'
    )
    gateway = RegistryToolGateway(rig.runner, identity(ORG_A))

    with pytest.raises(AgentToolPermissionError):
        await _agent(llm, gateway, ["json.extract"]).run({"text": "x"})

    [entry] = rig.audit.entries
    assert (entry.tool, entry.outcome) == ("json.extract", "denied")


async def test_execution_authorization_also_limits_agents() -> None:
    rig = builtin_rig()
    llm = MockProvider()
    llm.enqueue(
        '{"action": "tool", "tool": "json.extract", "arguments": {"data": {"a": 1}, "path": "a"}}'
    )
    gateway = RegistryToolGateway(
        rig.runner, identity(ORG_A, authorized=frozenset({"text.transform"}))
    )

    with pytest.raises(AgentToolPermissionError):
        await _agent(llm, gateway, ["json.extract"]).run({"text": "x"})

    assert [e.outcome for e in rig.audit.entries] == ["denied"]
