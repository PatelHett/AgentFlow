"""Helpers for the ADR-033 tests: a workflow that reads a mailbox through one connection."""

from typing import Any
from urllib.parse import parse_qs, urlparse

from fastapi.testclient import TestClient
from integration_helpers import Org

NODE = {
    "metadata": {"label": "n", "description": None, "position": {"x": 0, "y": 0}},
    "execution": {"timeout_seconds": None, "max_attempts": 1, "retry_backoff_seconds": 0},
    "inputs": [],
    "outputs": [],
}


def mailbox_definition(connection_id: str | None) -> dict[str, Any]:
    config: dict[str, Any] = {"tool": "mailbox.read", "arguments": {"limit": 3}}
    if connection_id is not None:
        config["connection_id"] = connection_id
    return {
        "schema_version": "1.0",
        "nodes": [
            {**NODE, "id": "start", "type": "trigger.manual", "category": "trigger", "config": {}},
            {**NODE, "id": "mail", "type": "action.tool", "category": "action", "config": config},
        ],
        "edges": [{"id": "e", "source": "start", "target": "mail", "source_handle": None}],
    }


def make_workflow(client: TestClient, org: Org, role: str = "editor") -> str:
    prefix = f"/organizations/{org.id}"
    project = client.post(
        f"{prefix}/projects", headers=org.headers[role], json={"name": "p"}
    ).json()["id"]
    workflow = client.post(
        f"{prefix}/workflows", headers=org.headers[role], json={"project_id": project, "name": "w"}
    ).json()["id"]
    return str(workflow)


def validate(
    client: TestClient, org: Org, workflow: str, connection_id: str | None, role: str = "editor"
) -> dict[str, Any]:
    response = client.post(
        f"/organizations/{org.id}/workflows/{workflow}/validate",
        headers=org.headers[role],
        json={"definition": mailbox_definition(connection_id)},
    )
    assert response.status_code == 200, response.text
    body: dict[str, Any] = response.json()
    return body


def enable_mailbox_tool(client: TestClient, org: Org) -> None:
    response = client.put(
        f"/organizations/{org.id}/tools/mailbox.read", headers=org.headers["admin"]
    )
    assert response.status_code == 200, response.text


def authorization_query(url: str) -> dict[str, str]:
    return {k: v[0] for k, v in parse_qs(urlparse(url).query).items()}
