"""ADR-034 field fill: POST /organizations/{org}/workflows/suggest-config. Mocked LLM, real auth
and database (tool grants, published Agent Versions)."""

import json
import uuid
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Any

import pytest
from auth_helpers import bearer, login, login_headers
from db_support import Builder
from fastapi.testclient import TestClient

from agentflow_llm import MockProvider, OpenAISettings
from app.api.dependencies import get_llm_provider, get_llm_settings


def _canvas_node(node_id: str, type_: str, config: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": node_id,
        "type": type_,
        "config": config,
        "metadata": {"label": node_id, "position": {"x": 0, "y": 0}},
    }


GRAPH = {
    "schema_version": "1.0",
    "nodes": [
        _canvas_node("start", "trigger.manual", {}),
        _canvas_node("mail_1", "action.tool", {"tool": "", "arguments": {}}),
        _canvas_node("sum_1", "agent.llm", {"prompt": ""}),
        _canvas_node("lonely", "action.transform", {"expression": ""}),
        _canvas_node("triage", "agent.run", {"agent_version_id": "", "inputs": {}}),
    ],
    "edges": [
        {"id": "e1", "source": "start", "target": "mail_1"},
        {"id": "e2", "source": "mail_1", "target": "sum_1"},
        {"id": "e3", "source": "sum_1", "target": "triage"},
    ],
}


@dataclass
class Setup:
    org: uuid.UUID
    other_org: uuid.UUID
    headers: dict[str, dict[str, str]]
    provider: MockProvider

    def url(self, org: uuid.UUID | None = None) -> str:
        return f"/organizations/{org or self.org}/workflows/suggest-config"


@pytest.fixture
def setup(client: TestClient, build: Builder) -> Iterator[Setup]:
    org, other = build.org(), build.org()
    for role in ("owner", "admin", "editor", "viewer"):
        user = client.get("/auth/me", headers=bearer(login(client, f"{role}@example.com")))
        build.member(org, uuid.UUID(user.json()["user_id"]), role)
    provider = MockProvider()
    client.app.dependency_overrides[get_llm_provider] = lambda: provider  # type: ignore[attr-defined]
    headers = {r: login_headers(client, f"{r}@example.com") for r in ("admin", "editor", "viewer")}
    yield Setup(org, other, headers, provider)


def body(**changes: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "node_type": "action.tool",
        "node_id": "mail_1",
        "instruction": "read my 5 newest unread emails",
        "current_config": {"tool": "", "arguments": {}},
        "graph": GRAPH,
    }
    return {**base, **changes}


def answer(config: dict[str, Any], explanation: str = "Sets it up.") -> str:
    return json.dumps({"config": config, "explanation": explanation, "warnings": []})


def suggest(client: TestClient, s: Setup, role: str = "editor", **changes: Any) -> Any:  # noqa: ANN401
    return client.post(s.url(), headers=s.headers[role], json=body(**changes))


def grant(client: TestClient, s: Setup, tool: str) -> None:
    response = client.put(f"/organizations/{s.org}/tools/{tool}", headers=s.headers["admin"])
    assert response.status_code == 200, response.text


def test_a_granted_tool_is_filled_with_valid_arguments(client: TestClient, setup: Setup) -> None:
    grant(client, setup, "mailbox.read")
    setup.provider.enqueue(
        answer({"tool": "mailbox.read", "arguments": {"limit": 5, "unread_only": True}})
    )

    response = suggest(client, setup)

    assert response.status_code == 200, response.text
    result = response.json()
    assert set(result) == {"config", "explanation", "warnings"}
    assert result["config"]["tool"] == "mailbox.read"
    assert result["config"]["arguments"] == {"limit": 5, "unread_only": True}
    assert result["config"].get("connection_id") is None
    assert any("select a connection" in w.lower() for w in result["warnings"])


@pytest.mark.parametrize(
    "config",
    [
        {"tool": "mailbox.read", "arguments": {"limit": 5}},  # registered, not granted here
        {"tool": "web.fetch", "arguments": {"url": "https://x"}},  # registered, not granted
    ],
)
def test_a_tool_that_is_not_granted_is_a_422(
    client: TestClient, setup: Setup, config: dict[str, Any]
) -> None:
    setup.provider.enqueue(answer(config))

    response = suggest(client, setup)

    assert response.status_code == 422
    assert "Traceback" not in response.text
    assert isinstance(response.json()["detail"], str)


def test_arguments_outside_the_tool_schema_are_a_422(client: TestClient, setup: Setup) -> None:
    grant(client, setup, "mailbox.read")
    setup.provider.enqueue(answer({"tool": "mailbox.read", "arguments": {"limit": 9000}}))

    assert suggest(client, setup).status_code == 422


@pytest.mark.parametrize(
    ("reference", "status"),
    [
        ("{{ nodes.mail_1.output.payload }}", 200),
        ("{{ nodes.lonely.output.payload }}", 422),
        ("{{ nodes.triage.output.payload }}", 422),
    ],
)
def test_references_must_name_upstream_nodes(
    client: TestClient, setup: Setup, reference: str, status: int
) -> None:
    setup.provider.enqueue(answer({"prompt": f"Summarize {reference}"}))

    response = suggest(
        client, setup, node_type="agent.llm", node_id="sum_1", current_config={"prompt": ""}
    )

    assert response.status_code == status, response.text


def test_agent_run_is_filled_only_with_a_published_version(
    client: TestClient, setup: Setup, build: Builder
) -> None:
    mine = str(build.agent_version(setup.org, build.agent(setup.org, "Triage")))
    theirs = str(build.agent_version(setup.other_org, build.agent(setup.other_org, "Theirs")))
    setup.provider.enqueue(answer({"agent_version_id": mine, "inputs": {}}))
    setup.provider.enqueue(answer({"agent_version_id": theirs, "inputs": {}}))

    ok = suggest(client, setup, node_type="agent.run", node_id="triage", current_config={})
    refused = suggest(client, setup, node_type="agent.run", node_id="triage", current_config={})

    assert ok.status_code == 200, ok.text
    assert ok.json()["config"]["agent_version_id"] == mine
    assert refused.status_code == 422
    assert theirs not in setup.provider.requests[0].messages[1].content


@pytest.mark.parametrize(
    "changes",
    [
        {"node_type": "control.for_each"},
        {"node_type": "shell.exec"},
        {"node_id": "not_in_graph"},
        {"instruction": "   "},
        {"instruction": "x" * 2001},
        {"graph": {"nodes": "x"}},
    ],
)
def test_bad_requests_are_422_and_never_reach_the_model(
    client: TestClient, setup: Setup, changes: dict[str, Any]
) -> None:
    response = suggest(client, setup, **changes)

    assert response.status_code == 422
    assert setup.provider.requests == []


def test_garbage_from_the_model_is_a_plain_422(client: TestClient, setup: Setup) -> None:
    setup.provider.enqueue("sk-SECRET not json at all")

    response = suggest(client, setup, node_type="action.transform", node_id="lonely")

    assert response.status_code == 422
    assert "SECRET" not in response.text
    assert "Traceback" not in response.text


def test_viewers_get_403_and_the_model_is_never_called(client: TestClient, setup: Setup) -> None:
    setup.provider.enqueue(answer({"expression": "1"}))

    response = suggest(client, setup, "viewer", node_type="action.transform", node_id="lonely")

    assert response.status_code == 403
    assert setup.provider.requests == []


def test_another_organization_is_not_found(client: TestClient, setup: Setup) -> None:
    response = client.post(setup.url(setup.other_org), headers=setup.headers["editor"], json=body())

    assert response.status_code == 404
    assert setup.provider.requests == []


def test_no_provider_is_503_after_authorization(client: TestClient, setup: Setup) -> None:
    app = client.app
    del app.dependency_overrides[get_llm_provider]  # type: ignore[attr-defined]
    app.dependency_overrides[get_llm_settings] = lambda: OpenAISettings(  # type: ignore[attr-defined]
        _env_file=None, openai_api_key=None
    )

    viewer = suggest(client, setup, "viewer")
    editor = suggest(client, setup)

    assert viewer.status_code == 403
    assert editor.status_code == 503
    assert editor.json()["code"] == "PROVIDER_NOT_CONFIGURED"
