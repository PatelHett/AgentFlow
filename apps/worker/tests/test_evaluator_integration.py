"""ADR-025 / ADR-026 / ADR-027 together: what an Evaluator run may not do, and the one Step pool.

An Evaluator is an ordinary Agent run with ``role = "evaluator"``. Whatever its Agent Version
says, it is Autonomous, holds no ``memory.*`` Tool, has no delegates and delegation depth 0; and
the tokens and tool calls of every attempt, of every delegate those attempts called and of every
Evaluator call come out of one Step pool.
"""

import json
import uuid
from dataclasses import dataclass
from typing import Any

import pytest
from execution_support import ORG
from pydantic import BaseModel

from agentflow_llm import MockProvider
from agentflow_tools import InMemoryAuditSink, InMemoryToolPermissions, ToolRegistry, ToolRunner
from agentflow_tools.testing import MockTool, mock_tool
from worker.agent_versions import InMemoryAgentVersionLoader
from worker.errors import NodeExecutionError
from worker.plan import PlanNode
from worker.registry import NodeContext, NodeRegistry, NodeResult, default_registry

pytestmark = pytest.mark.anyio

EXECUTION = uuid.UUID("00000000-0000-0000-0000-0000000000e3")


class AnyIn(BaseModel):
    q: str = ""


class AnyOut(BaseModel):
    found: str = ""


def final(**output: Any) -> str:  # noqa: ANN401
    return json.dumps({"action": "final", "output": output})


def verdict(v: str) -> str:
    return final(verdict=v, reasons=[], suggested_fixes=[])


def call(tool: str, **arguments: Any) -> str:  # noqa: ANN401
    return json.dumps({"action": "tool", "tool": tool, "arguments": arguments})


@dataclass
class Rig:
    registry: NodeRegistry
    llm: MockProvider
    lookup: MockTool
    memory_write: MockTool
    memory_read: MockTool
    versions: InMemoryAgentVersionLoader

    def agent(self, name: str, **changes: Any) -> uuid.UUID:  # noqa: ANN401
        settings = {
            "name": name,
            "system_prompt": f"You are the {name}.",
            "provider": "openai",
            "model": "gpt-4o-mini",
            "temperature": 0.0,
            "allowed_tools": [],
            "limits": {"max_tool_calls": 3, "max_retries": 1, "timeout_seconds": 30},
            "execution_mode": "approval",
            **changes,
        }
        return self.versions.add(ORG, settings)

    async def run(self, agent: uuid.UUID, judge: uuid.UUID) -> NodeResult:
        config = {
            "agent_version_id": str(agent),
            "evaluator": {
                "agent_version_id": str(judge),
                "rubric": "Be polite.",
                "max_attempts": 3,
                "on_exhausted": "fail",
            },
        }
        ctx = NodeContext(
            organization_id=ORG,
            execution_id=EXECUTION,
            node=PlanNode(id="writer", type="agent.run", config=config),
            trigger_input={"q": "hi"},
            upstream={},
            attempt=1,
        )
        return await self.registry.handler("agent.run")(ctx)

    async def failure(self, agent: uuid.UUID, judge: uuid.UUID) -> NodeExecutionError:
        with pytest.raises(NodeExecutionError) as info:
            await self.run(agent, judge)
        return info.value


@pytest.fixture
def rig() -> Rig:
    lookup = mock_tool("data.lookup", AnyIn, AnyOut, result=AnyOut(found="x"))
    memory_write = mock_tool("memory.write", AnyIn, AnyOut, result=AnyOut(found="w"))
    memory_read = mock_tool("memory.read", AnyIn, AnyOut, result=AnyOut(found="r"))
    registry = ToolRegistry()
    for tool in (lookup, memory_write, memory_read):
        registry.register(tool.spec)
    registry.seal()
    granted = {"data.lookup", "memory.write", "memory.read"}
    runner = ToolRunner(registry, InMemoryToolPermissions({ORG: granted}), InMemoryAuditSink())
    llm = MockProvider()
    versions = InMemoryAgentVersionLoader()
    node_registry = default_registry(lambda: llm, tools=runner, agent_versions=versions)
    return Rig(node_registry, llm, lookup, memory_write, memory_read, versions)


async def test_an_evaluator_cannot_delegate_even_when_its_agent_version_lists_delegates(
    rig: Rig,
) -> None:
    helper = rig.agent("helper")
    writer = rig.agent("writer")
    judge = rig.agent(
        "judge",
        delegates=[str(helper)],
        limits={
            "max_tool_calls": 3,
            "max_retries": 1,
            "timeout_seconds": 30,
            "delegation_depth": 2,
        },
    )
    rig.llm.enqueue(final(answer="a"))
    rig.llm.enqueue(call("agent.helper", task="do it for me"))
    rig.llm.enqueue(final(answer="would be the helper's"))  # never consumed by the helper

    error = await rig.failure(writer, judge)

    assert error.details is not None
    assert error.details["error_code"] == "EvaluatorFailed"
    assert error.details["cause"] == "ToolDenied"
    assert len(rig.llm.requests) == 2  # writer, judge: the helper never ran


async def test_an_evaluator_holds_no_memory_tool_and_none_of_them_runs(rig: Rig) -> None:
    writer = rig.agent("writer")
    judge = rig.agent("judge", allowed_tools=["memory.write", "memory.read"])
    rig.llm.enqueue(final(answer="a"))
    rig.llm.enqueue(call("memory.write", q="remember this"))

    error = await rig.failure(writer, judge)

    assert error.details is not None
    assert error.details["cause"] == "ToolDenied"
    assert rig.memory_write.calls == []

    rig.llm.enqueue(final(answer="a"))
    rig.llm.enqueue(call("memory.read", q="anything"))
    error = await rig.failure(writer, judge)

    assert error.details is not None
    assert error.details["cause"] == "ToolDenied"
    assert rig.memory_read.calls == []


async def test_the_tool_calls_of_a_delegate_come_out_of_the_steps_pool(rig: Rig) -> None:
    helper = rig.agent("helper", allowed_tools=["data.lookup"])
    limits = {"max_tool_calls": 2, "max_retries": 1, "timeout_seconds": 30, "delegation_depth": 1}
    writer = rig.agent("writer", delegates=[str(helper)], limits=limits)
    judge = rig.agent("judge")
    rig.llm.enqueue(call("agent.helper", task="look it up"))  # 1 call on the writer
    rig.llm.enqueue(call("data.lookup", q="a"))  # 1 call in the delegate: the pool is spent
    rig.llm.enqueue(final(result="found"))
    rig.llm.enqueue(final(answer="a"))
    rig.llm.enqueue(verdict("fail"))
    rig.llm.enqueue(call("agent.helper", task="again"))  # attempt 2 has no call left

    error = await rig.failure(writer, judge)

    assert error.details is not None
    assert error.details["error_code"] == "AgentMaxToolCalls"
    assert len(rig.lookup.calls) == 1


async def test_the_tokens_of_a_delegate_and_of_the_evaluator_come_out_of_one_pool(
    rig: Rig,
) -> None:
    helper = rig.agent("helper")
    limits = {"max_tool_calls": 3, "max_retries": 1, "timeout_seconds": 30, "max_tokens": 100}
    writer = rig.agent("writer", delegates=[str(helper)], limits=limits)
    judge = rig.agent("judge")
    rig.llm.enqueue(call("agent.helper", task="x"), prompt_tokens=10, completion_tokens=5)
    rig.llm.enqueue(final(result="r"), prompt_tokens=40, completion_tokens=10)  # the delegate
    rig.llm.enqueue(final(answer="a"), prompt_tokens=10, completion_tokens=5)  # 80 so far
    rig.llm.enqueue(verdict("fail"), prompt_tokens=15, completion_tokens=10)  # 105 > 100
    rig.llm.enqueue(final(answer="b"))  # never reached

    error = await rig.failure(writer, judge)

    assert error.details is not None
    assert error.details["error_code"] == "AgentBudgetExceeded"
    assert len(rig.llm.requests) == 4  # the second attempt never started
    assert len(error.details["evaluation"]["attempts"]) == 2
