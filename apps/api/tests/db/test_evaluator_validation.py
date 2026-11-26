"""ADR-027 over HTTP: the Evaluator setting of an `agent.run` node is checked against the
organization's own Agent Versions when a Workflow is validated (and so when it is saved)."""

import uuid
from typing import Any

import pytest
from agent_helpers import agent_url, create, grant, publish
from db_support import Builder
from fastapi.testclient import TestClient
from integration_helpers import Org, make_org

pytestmark = pytest.mark.usefixtures("agent_resolver")

NO_NESTING = {"max_tool_calls": 5, "max_retries": 2, "timeout_seconds": 120, "delegation_depth": 0}


def _definition(agent: str, judge: str, **evaluator: Any) -> dict[str, Any]:  # noqa: ANN401
    node: dict[str, Any] = {
        "metadata": {"label": "n", "description": None, "position": {"x": 0, "y": 0}},
        "execution": {"timeout_seconds": None, "max_attempts": 1, "retry_backoff_seconds": 0},
        "inputs": [],
        "outputs": [],
    }
    config = {
        "agent_version_id": agent,
        "inputs": {},
        "evaluator": {"agent_version_id": judge, "rubric": "Be polite.", **evaluator},
    }
    return {
        "schema_version": "1.0",
        "nodes": [
            {**node, "id": "start", "type": "trigger.manual", "category": "trigger", "config": {}},
            {**node, "id": "w", "type": "agent.run", "category": "agent", "config": config},
            {**node, "id": "out", "type": "output", "category": "output", "config": {}},
        ],
        "edges": [
            {"id": "e1", "source": "start", "target": "w", "source_handle": None},
            {"id": "e2", "source": "w", "target": "out", "source_handle": None},
        ],
    }


def _issues(client: TestClient, org: Org, workflow: uuid.UUID, definition: dict[str, Any]) -> Any:  # noqa: ANN401
    body = client.post(
        f"/organizations/{org.id}/workflows/{workflow}/validate",
        headers=org.headers["viewer"],
        json={"definition": definition},
    ).json()
    return body["valid"], {i["code"]: i["severity"] for i in body["issues"]}


def _version(client: TestClient, org: Org, name: str, **changes: Any) -> tuple[str, dict[str, Any]]:  # noqa: ANN401
    agent = create(client, org, name=name, **changes)
    return publish(client, org, agent["id"]).json()["id"], agent


def test_evaluator_versions_are_checked_against_the_organizations_own_versions(
    client: TestClient, build_org: Org, build: Builder
) -> None:
    workflow = build.workflow(build_org.id, build.project(build_org.id))
    writer, _ = _version(client, build_org, "writer")
    judge, judge_agent = _version(client, build_org, "judge", limits=NO_NESTING)
    nested, _ = _version(client, build_org, "nesting judge")  # default delegation depth is 1
    grant(client, build_org, "http.request")
    risky, _ = _version(
        client, build_org, "risky judge", limits=NO_NESTING, allowed_tools=["http.request"]
    )
    other = make_org(client, build, "b")
    foreign, _ = _version(client, other, "theirs", limits=NO_NESTING)

    assert _issues(client, build_org, workflow, _definition(writer, judge)) == (True, {})
    assert _issues(client, build_org, workflow, _definition(writer, str(uuid.uuid4())))[1] == {
        "EVALUATOR_NOT_FOUND": "error"
    }
    assert _issues(client, build_org, workflow, _definition(writer, foreign))[1] == {
        "EVALUATOR_NOT_FOUND": "error"  # another organization's version is never confirmed
    }
    assert _issues(client, build_org, workflow, _definition(writer, nested))[1] == {
        "EVALUATOR_NESTED": "error"
    }
    assert _issues(client, build_org, workflow, _definition(writer, risky))[1] == {
        "EVALUATOR_SENSITIVE_TOOL": "error"
    }
    assert _issues(client, build_org, workflow, _definition(writer, judge, max_attempts=4))[1] == {
        "INVALID_NODE_CONFIG": "error"
    }

    archived = client.post(
        agent_url(build_org, f"/{judge_agent['id']}/archive"), headers=build_org.headers["editor"]
    )
    assert archived.status_code == 200
    assert _issues(client, build_org, workflow, _definition(writer, judge))[1] == {
        "EVALUATOR_NOT_FOUND": "error"  # an archived Agent takes no new references
    }
