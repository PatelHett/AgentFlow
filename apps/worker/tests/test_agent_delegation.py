"""ADR-025: agent delegation (agent-as-tool) on the ADR-020 ``agent.run`` executor.

Driven through the ``agent.run`` handler like ``test_agent_run.py``: in-memory ports, mock tools,
mock LLM. One scripted LLM serves every level in call order (supervisor, then the delegate it
called, then the supervisor again).
"""

import json
import uuid
from dataclasses import dataclass
from typing import Any

import pytest
from execution_support import ORG
from pydantic import BaseModel

from agentflow_llm import MockProvider
from agentflow_tools import (
    ApprovalGrant,
    InMemoryAuditSink,
    InMemoryToolPermissions,
    ToolRegistry,
    ToolRunner,
)
from agentflow_tools.testing import MockTool, mock_tool
from worker.agent_versions import InMemoryAgentVersionLoader
from worker.approvals import ApprovalNeededError
from worker.errors import NodeExecutionError
from worker.plan import PlanNode
from worker.registry import NodeContext, NodeRegistry, NodeResult, default_registry

pytestmark = pytest.mark.anyio

EXECUTION = uuid.UUID("00000000-0000-0000-0000-0000000000e1")
FINAL = '{"action": "final", "output": {"answer": "done"}}'


class SendIn(BaseModel):
    to: str


class SendOut(BaseModel):
    sent: bool


class LookupIn(BaseModel):
    q: str


class LookupOut(BaseModel):
    found: str


def call(tool: str, **arguments: Any) -> str:  # noqa: ANN401
    return json.dumps({"action": "tool", "tool": tool, "arguments": arguments})


def final(**output: Any) -> str:  # noqa: ANN401
    return json.dumps({"action": "final", "output": output})


class ApprovedOnce:
    def __init__(self) -> None:
        self.approved: set[str] = set()
        self.used: set[str] = set()

    async def verify(
        self,
        organization_id: uuid.UUID,
        grant: ApprovalGrant,
        tool: str,
        arguments_digest: str,
        execution_id: uuid.UUID | None,
    ) -> bool:
        if grant.token not in self.approved or grant.token in self.used:
            return False
        self.used.add(grant.token)
        return True


@dataclass
class Rig:
    registry: NodeRegistry
    llm: MockProvider
    send: MockTool
    lookup: MockTool
    permissions: InMemoryToolPermissions
    versions: InMemoryAgentVersionLoader
    audit: InMemoryAuditSink
    verifier: ApprovedOnce

    def agent(self, name: str, **changes: Any) -> uuid.UUID:  # noqa: ANN401
        settings: dict[str, Any] = {
            "name": name,
            "system_prompt": f"You are {name}.",
            "provider": "openai",
            "model": "gpt-test",
            "allowed_tools": [],
            "limits": {"max_tool_calls": 5, "max_retries": 0, "timeout_seconds": 30},
            "execution_mode": "approval",
        }
        return self.versions.add(ORG, {**settings, **changes})

    async def run(self, version_id: uuid.UUID, approval: uuid.UUID | None = None) -> NodeResult:
        ctx = NodeContext(
            organization_id=ORG,
            execution_id=EXECUTION,
            node=PlanNode(
                id="agent", type="agent.run", config={"agent_version_id": str(version_id)}
            ),
            trigger_input={"q": "hi"},
            upstream={},
            attempt=1,
            approval_request_id=approval,
        )
        return await self.registry.handler("agent.run")(ctx)

    async def failure(self, version_id: uuid.UUID) -> NodeExecutionError:
        with pytest.raises(NodeExecutionError) as info:
            await self.run(version_id)
        return info.value


@pytest.fixture
def rig() -> Rig:
    send = mock_tool(
        "mail.send", SendIn, SendOut, result=SendOut(sent=True), requires_approval=True
    )
    lookup = mock_tool("data.lookup", LookupIn, LookupOut, result=LookupOut(found="x"))
    registry = ToolRegistry()
    registry.register(send.spec)
    registry.register(lookup.spec)
    registry.seal()
    audit = InMemoryAuditSink()
    permissions = InMemoryToolPermissions({ORG: {"mail.send", "data.lookup"}})
    verifier = ApprovedOnce()
    runner = ToolRunner(registry, permissions, audit, approvals=verifier)
    llm = MockProvider()
    versions = InMemoryAgentVersionLoader()
    node_registry = default_registry(lambda: llm, tools=runner, agent_versions=versions)
    return Rig(node_registry, llm, send, lookup, permissions, versions, audit, verifier)


# -- acceptance: a Supervisor calls a delegate -------------------------------------------------


async def test_a_supervisor_calls_a_delegate_and_the_nested_trace_is_stored(rig: Rig) -> None:
    researcher = rig.agent("researcher", allowed_tools=["data.lookup"])
    supervisor = rig.agent("supervisor", delegates=[str(researcher)])
    rig.llm.enqueue(call("agent.researcher", task="find x", context={"topic": "x"}))
    rig.llm.enqueue(call("data.lookup", q="x"), prompt_tokens=10, completion_tokens=2)
    rig.llm.enqueue(final(summary="x is here"), prompt_tokens=20, completion_tokens=3)
    rig.llm.enqueue(final(answer="ok"), prompt_tokens=30, completion_tokens=4)

    result = await rig.run(supervisor)

    assert result.output == {"answer": "ok"}
    assert result.details is not None
    # the delegate's result reached the Supervisor as a labelled Tool result
    supervisor_view = rig.llm.requests[-1].messages[-1].content
    assert "Result of tool agent.researcher" in supervisor_view
    assert "x is here" in supervisor_view
    assert '"status":"succeeded"' in supervisor_view
    # the whole delegate run is nested under the Supervisor's Tool call
    assert [c["name"] for c in result.details["tool_calls"]] == ["agent.researcher"]
    nested = result.details["tool_calls"][0]["delegate"]
    assert nested["agent_version_id"] == str(researcher)
    assert nested["depth"] == 1
    assert nested["status"] == "succeeded"
    assert nested["model"] == "gpt-test"
    assert nested["result"] == {"summary": "x is here"}
    assert [c["name"] for c in nested["tool_calls"]] == ["data.lookup"]
    assert (nested["prompt_tokens"], nested["completion_tokens"]) == (30, 5)
    assert len(rig.lookup.calls) == 1
