"""ADR-031 at run time in the ``agent.run`` executor, and ADR-021's audit identity: an Agent
Version holding a private-data Tool and an egress Tool only runs with the Owner/Admin override, and
then every egress call needs an approved Approval. The audit names the exact Agent Version."""

import json
import uuid
from typing import Any

import pytest
from execution_support import ORG
from pydantic import BaseModel

from agentflow_execution import ErrorType
from agentflow_llm import MockProvider
from agentflow_tools import (
    InMemoryAuditSink,
    InMemoryToolPermissions,
    ToolRegistry,
    ToolRunner,
)
from agentflow_tools.testing import mock_tool
from worker.agent_versions import InMemoryAgentVersionLoader
from worker.approvals import ApprovalNeededError
from worker.errors import NodeExecutionError
from worker.plan import PlanNode
from worker.registry import NodeContext, default_registry

pytestmark = pytest.mark.anyio

FINAL = '{"action": "final", "output": {"answer": "done"}}'


class In(BaseModel):
    q: str


class Out(BaseModel):
    r: str


def _setup() -> tuple[Any, MockProvider, Any, Any, InMemoryAuditSink, InMemoryAgentVersionLoader]:
    private = mock_tool("mail.peek", In, Out, result=Out(r="secret"), private_data=True)
    egress = mock_tool("web.ping", In, Out, result=Out(r="sent"), egress=True)
    registry = ToolRegistry()
    registry.register(private.spec)
    registry.register(egress.spec)
    registry.seal()
    audit = InMemoryAuditSink()
    runner = ToolRunner(registry, InMemoryToolPermissions({ORG: {"mail.peek", "web.ping"}}), audit)
    llm = MockProvider()
    versions = InMemoryAgentVersionLoader()
    node_registry = default_registry(lambda: llm, tools=runner, agent_versions=versions)
    return node_registry, llm, private, egress, audit, versions


def _version(versions: InMemoryAgentVersionLoader, **changes: Any) -> uuid.UUID:  # noqa: ANN401
    settings: dict[str, Any] = {
        "name": "mixed",
        "system_prompt": "You help.",
        "provider": "openai",
        "model": "gpt-test",
        "allowed_tools": ["mail.peek", "web.ping"],
        "execution_mode": "approval",
    }
    return versions.add(ORG, {**settings, **changes})


async def _run(registry: Any, version: uuid.UUID) -> Any:  # noqa: ANN401
    ctx = NodeContext(
        organization_id=ORG,
        execution_id=uuid.uuid4(),
        node=PlanNode(id="agent", type="agent.run", config={"agent_version_id": str(version)}),
        trigger_input={},
        upstream={},
        attempt=1,
    )
    return await registry.handler("agent.run")(ctx)


async def test_a_version_holding_both_kinds_of_tool_without_the_override_does_not_run() -> None:
    registry, llm, private, egress, _, versions = _setup()

    with pytest.raises(NodeExecutionError) as error:
        await _run(registry, _version(versions))

    assert error.value.error_type is ErrorType.AGENT_FAILED
    assert llm.requests == [] and private.calls == [] and egress.calls == []


async def test_with_the_override_every_egress_call_needs_an_approval() -> None:
    registry, llm, private, egress, _, versions = _setup()
    llm.enqueue(json.dumps({"action": "tool", "tool": "mail.peek", "arguments": {"q": "a"}}))
    llm.enqueue(json.dumps({"action": "tool", "tool": "web.ping", "arguments": {"q": "x"}}))

    with pytest.raises(ApprovalNeededError) as paused:
        await _run(registry, _version(versions, private_egress_override=True))

    assert paused.value.needed.tool == "web.ping"  # the egress call waits for a person
    assert len(private.calls) == 1  # reading is allowed
    assert egress.calls == []  # nothing left the platform


async def test_the_audit_names_the_agent_version_that_made_the_call() -> None:
    registry, llm, _, _, audit, versions = _setup()
    llm.enqueue(json.dumps({"action": "tool", "tool": "mail.peek", "arguments": {"q": "a"}}))
    llm.enqueue(FINAL)
    version = _version(versions, allowed_tools=["mail.peek"])

    await _run(registry, version)

    assert [e.agent_version_id for e in audit.entries if e.tool == "mail.peek"] == [str(version)]
