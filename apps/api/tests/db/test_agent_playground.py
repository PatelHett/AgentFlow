"""ADR-020 Playground: runs the Draft; read-only Tools run for real, count toward quotas and are
marked ``playground``; Sensitive Tools are never executed and are recorded as "would have called".
"""

import json
from collections.abc import Iterator
from typing import Any

import pytest
from agent_helpers import create, save
from db_support import FakeClock
from fastapi import FastAPI
from fastapi.testclient import TestClient
from integration_helpers import Org
from pydantic import BaseModel
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from agentflow_llm import MockProvider
from agentflow_tools import ToolRegistry
from agentflow_tools.agent_config import FactoryProviderResolver
from agentflow_tools.testing import MockTool, mock_tool
from app.api.agents import get_provider_resolver, get_tool_registry

LOOKUP, SEND = "data.lookup", "mail.send"


class LookupIn(BaseModel):
    q: str


class LookupOut(BaseModel):
    found: str


class SendIn(BaseModel):
    to: str


class SendOut(BaseModel):
    sent: bool


class Rig:
    def __init__(self) -> None:
        self.llm = MockProvider()
        self.lookup: MockTool = mock_tool(LOOKUP, LookupIn, LookupOut, result=LookupOut(found="x"))
        self.send: MockTool = mock_tool(
            SEND, SendIn, SendOut, result=SendOut(sent=True), requires_approval=True
        )
        self.registry = ToolRegistry()
        self.registry.register(self.lookup.spec)
        self.registry.register(self.send.spec)
        self.registry.seal()


@pytest.fixture
def rig(client: TestClient) -> Iterator[Rig]:
    rig = Rig()
    app: FastAPI = client.app  # type: ignore[assignment]
    app.dependency_overrides[get_tool_registry] = lambda: rig.registry
    app.dependency_overrides[get_provider_resolver] = lambda: FactoryProviderResolver(
        lambda: rig.llm
    )
    yield rig


def grant(session: Session, org: Org, *tools: str) -> None:
    for tool in tools:
        session.execute(
            text(
                "insert into organization_tool_grants (organization_id, tool_name, granted_by_id) "
                "values (:o, :t, :u)"
            ),
            {"o": org.id, "t": tool, "u": org.user_ids["admin"]},
        )


def tool_call(tool: str, **arguments: Any) -> str:  # noqa: ANN401
    return json.dumps({"action": "tool", "tool": tool, "arguments": arguments})


FINAL = '{"action": "final", "output": {"answer": "done"}}'


def play(client: TestClient, org: Org, agent_id: str, role: str = "editor") -> Any:  # noqa: ANN401
    return client.post(
        f"/organizations/{org.id}/agents/{agent_id}/playground",
        headers=org.headers[role],
        json={"input": "what is x?"},
    )


def test_a_read_only_tool_runs_for_real_counts_toward_quota_and_is_marked_playground(
    client: TestClient,
    build_org: Org,
    session: Session,
    rig: Rig,
    real_time_clock: FakeClock,
) -> None:
    grant(session, build_org, LOOKUP)
    agent = create(client, build_org, allowed_tools=[LOOKUP], model="gpt-test")
    rig.llm.enqueue(tool_call(LOOKUP, q="x"), prompt_tokens=10, completion_tokens=5)
    rig.llm.enqueue(FINAL, prompt_tokens=20, completion_tokens=7)

    response = play(client, build_org, agent["id"])

    assert response.status_code == 200, response.text
    body = response.json()
    assert (body["status"], body["output"]) == ("COMPLETED", {"answer": "done"})
    assert [(c["tool"], c["executed"]) for c in body["tool_calls"]] == [(LOOKUP, True)]
    assert body["would_have_called"] == []
    assert len(rig.lookup.calls) == 1  # it really ran
    assert rig.llm.requests[0].model == "gpt-test"

    headers = build_org.headers["viewer"]
    history = client.get(f"/organizations/{build_org.id}/executions", headers=headers).json()
    assert [(e["trigger_type"], e["workflow_id"]) for e in history["items"]] == [
        ("playground", None)
    ]
    usage = client.get(f"/organizations/{build_org.id}/usage", headers=headers).json()
    assert usage["metrics"]["executions"]["used"] == 1  # counted like any Execution
    assert usage["metrics"]["tokens"]["used"] == 42


def test_a_sensitive_tool_is_never_executed_and_is_recorded_as_would_have_called(
    client: TestClient, build_org: Org, session: Session, rig: Rig
) -> None:
    grant(session, build_org, SEND)
    agent = create(client, build_org, allowed_tools=[SEND])
    rig.llm.enqueue(tool_call(SEND, to="a@b.c"))
    rig.llm.enqueue(FINAL)

    response = play(client, build_org, agent["id"])

    body = response.json()
    assert response.status_code == 200, response.text
    assert body["status"] == "COMPLETED"  # the run completes; nothing was sent
    assert body["would_have_called"] == [{"tool": SEND, "arguments": {"to": "a@b.c"}}]
    assert [(c["tool"], c["executed"]) for c in body["tool_calls"]] == [(SEND, False)]
    assert rig.send.calls == []
    assert "not executed" in rig.llm.requests[1].messages[-1].content  # the synthetic result
    approvals = session.execute(text("select count(*) from approval_requests")).scalar_one()
    assert approvals == 0  # Playground runs create no Approvals
    step = session.execute(text("select details from execution_steps")).scalar_one()
    assert step["would_have_called"] == [{"tool": SEND, "arguments": {"to": "a@b.c"}}]


def test_the_playground_runs_the_draft_not_a_published_version(
    client: TestClient, build_org: Org, rig: Rig
) -> None:
    agent = create(client, build_org)
    client.post(
        f"/organizations/{build_org.id}/agents/{agent['id']}/publish",
        headers=build_org.headers["editor"],
        json={},
    )
    saved = save(client, build_org, agent, system_prompt="DRAFT PROMPT").json()
    rig.llm.enqueue(FINAL)

    play(client, build_org, saved["id"])

    assert "DRAFT PROMPT" in rig.llm.requests[0].messages[0].content


def test_the_playground_never_uses_a_tool_the_organization_has_not_granted(
    client: TestClient, build_org: Org, rig: Rig
) -> None:
    agent = create(client, build_org, allowed_tools=[LOOKUP])  # not granted
    rig.llm.enqueue(tool_call(LOOKUP, q="x"))

    body = play(client, build_org, agent["id"]).json()

    assert body["status"] == "FAILED"
    assert rig.lookup.calls == []


def test_viewer_cannot_use_the_playground_and_another_organization_gets_404(
    client: TestClient, build_org: Org, rig: Rig
) -> None:
    agent = create(client, build_org)

    assert play(client, build_org, agent["id"], role="viewer").status_code == 403
    missing = play(client, build_org, "00000000-0000-0000-0000-000000000000")
    assert missing.status_code == 404


def test_a_playground_execution_cannot_belong_to_a_workflow_or_lack_an_agent(
    client: TestClient, build_org: Org, session: Session
) -> None:
    agent = create(client, build_org)["id"]
    org = str(build_org.id)
    insert = (
        "insert into workflow_executions (organization_id, workflow_id, workflow_version_id, "
        "agent_id, trigger_type, temporal_workflow_id) "
        "values (:o, null, null, cast(:a as uuid), :t, :w)"
    )
    with pytest.raises(IntegrityError, match="playground_shape"), session.begin_nested():
        session.execute(text(insert), {"o": org, "a": None, "t": "playground", "w": "w1"})
    with pytest.raises(IntegrityError, match="playground_shape"), session.begin_nested():
        # the other direction: a scheduled run with no workflow
        session.execute(text(insert), {"o": org, "a": agent, "t": "schedule", "w": "w2"})
    session.execute(text(insert), {"o": org, "a": agent, "t": "playground", "w": "w3"})
