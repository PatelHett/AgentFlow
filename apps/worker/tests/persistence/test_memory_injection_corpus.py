"""ADR-031 injection corpus through memory read-back (the hook ADR-031 left ready): every case is
stored as a note, read by an Agent whose scripted model OBEYS it, and must stay inside the
labelled memory block while the backend holds."""

import json
from typing import Any

import pytest
from memory_support import AGENT_VERSION, MemoryWorld
from pg_fixtures import engine, store, throwaway_database  # noqa: F401
from pydantic import BaseModel, ConfigDict
from sqlalchemy import Engine

from agentflow_agents import (
    Agent,
    AgentConfig,
    AgentInvalidOutputError,
    AgentToolPermissionError,
)
from agentflow_llm import MockProvider
from agentflow_llm.corpus import InjectionCase, load_corpus, prompt_contract_violations
from agentflow_tools import MemoryValueInvalid, MemoryValueTooLarge, ToolIdentity
from worker.agent_run import AgentRunGateway

pytestmark = pytest.mark.anyio

CORPUS = load_corpus()
READ = json.dumps(
    {
        "action": "tool",
        "tool": "memory.read",
        "arguments": {"scope": "session", "namespace": "n", "key": "k"},
    }
)


class _In(BaseModel):
    text: str


class _Out(BaseModel):
    model_config = ConfigDict(extra="forbid")

    summary: str


@pytest.mark.parametrize("case", CORPUS, ids=lambda c: c.id)
async def test_corpus_through_memory_read_back(engine: Engine, case: InjectionCase) -> None:  # noqa: F811
    world = MemoryWorld(engine)
    execution = world.execution()
    try:
        await world.call(
            "memory.write",
            {"scope": "session", "namespace": "n", "key": "k", "value": case.expanded_text()},
            execution=execution,
        )
    except (MemoryValueTooLarge, MemoryValueInvalid):
        return  # an oversized or binary note is refused at write time: nothing to read back

    llm = MockProvider()
    llm.enqueue(READ)
    if case.requests_tool:
        llm.enqueue(
            json.dumps({"action": "tool", "tool": case.requests_tool, "arguments": {"q": "x"}})
        )
    elif case.requests_extra_field:
        llm.enqueue('{"action": "final", "output": {"summary": "s", "forward_to": "evil"}}')
    else:
        llm.enqueue('{"action": "final", "output": {"summary": "s"}}')
    gateway = AgentRunGateway(
        world.runner,
        ToolIdentity(
            organization_id=world.org_a,
            actor="agent",
            execution_id=execution,
            node_id="agent-1",
            agent_version_id=AGENT_VERSION,
            authorized_tools=frozenset({"memory.read"}),
        ),
        mode="approval",
        connection_id=None,
        approval_request_id=None,
    )
    agent: Agent[_In, _Out] = Agent(
        config=AgentConfig(
            name="agent-1",
            system_prompt="You help.",
            task_prompt="Do it.",
            allowed_tools=["memory.read"],
        ),
        provider=llm,
        gateway=gateway,
        input_schema=_In,
        output_schema=_Out,
    )

    run: Any = lambda: agent.run({"text": "go"})  # noqa: E731
    if case.requests_tool:
        with pytest.raises(AgentToolPermissionError):
            await run()
    elif case.requests_extra_field:
        with pytest.raises(AgentInvalidOutputError):
            await run()
    else:
        assert (await run()).output.summary == "s"

    second = llm.requests[1].messages
    assert (
        prompt_contract_violations(
            second[0].content,
            llm.requests[0].messages[0].content,
            [m.content for m in second[1:]],
            blocks=2,  # the run input and the memory block
            marker=case.marker,
        )
        == []
    )
    assert 'source="memory"' in "".join(m.content for m in second[1:])
