"""Helpers shared by the ADR-030 (Bundle) and ADR-029 (Template) tests."""

import copy
import json
import uuid
from typing import Any

from agent_helpers import create, grant, publish
from fastapi.testclient import TestClient
from integration_helpers import Org

from app.services.bundle_format import seal

NODE: dict[str, Any] = {
    "metadata": {"label": "n", "description": None, "position": {"x": 0, "y": 0}},
    "execution": {"timeout_seconds": None, "max_attempts": 1, "retry_backoff_seconds": 0},
    "inputs": [],
    "outputs": [],
}
MAILBOX = "mailbox.read"


def node(node_id: str, type_: str, category: str, config: dict[str, Any]) -> dict[str, Any]:
    return {
        **copy.deepcopy(NODE),
        "id": node_id,
        "type": type_,
        "category": category,
        "config": config,
    }


def edge(edge_id: str, source: str, target: str) -> dict[str, Any]:
    return {"id": edge_id, "source": source, "target": target, "source_handle": None}


def definition(agent_version_id: str, connection_id: str | None = None) -> dict[str, Any]:
    """manual -> mailbox.read -> agent.run -> output (the Unread Message Summary shape)."""
    return {
        "schema_version": "1.0",
        "nodes": [
            node("start", "trigger.manual", "trigger", {}),
            node(
                "read",
                "action.tool",
                "action",
                {
                    "tool": MAILBOX,
                    "arguments": {"limit": 5, "unread_only": True},
                    "connection_id": connection_id,
                },
            ),
            node(
                "sum",
                "agent.run",
                "agent",
                {
                    "agent_version_id": agent_version_id,
                    "inputs": {"messages": "{{ nodes.read.output.messages }}"},
                },
            ),
            node("out", "output", "output", {}),
        ],
        "edges": [edge("e1", "start", "read"), edge("e2", "read", "sum"), edge("e3", "sum", "out")],
    }


def make_project(client: TestClient, org: Org, name: str = "Main", role: str = "editor") -> str:
    r = client.post(
        f"/organizations/{org.id}/projects", headers=org.headers[role], json={"name": name}
    )
    assert r.status_code == 201, r.text
    return str(r.json()["id"])


class Fixture:
    """A Workflow that has a Connection id, an Agent Version and a Tool, in one organization."""

    def __init__(self, client: TestClient, org: Org, *, tag: str = "a") -> None:
        self.client, self.org = client, org
        self.project_id = make_project(client, org, f"Project {tag}")
        self.connection_id = str(uuid.uuid4())
        grant(client, org, MAILBOX)
        self.agent = create(client, org, name=f"Summarizer {tag}", system_prompt="You summarise.")
        published = publish(client, org, self.agent["id"]).json()
        self.agent_version_id: str = published["id"]
        wf = client.post(
            f"/organizations/{org.id}/workflows",
            headers=org.headers["editor"],
            json={
                "project_id": self.project_id,
                "name": f"Summary {tag}",
                "description": "Summarise unread mail.",
            },
        )
        assert wf.status_code == 201, wf.text
        self.workflow_id: str = wf.json()["id"]
        v = client.post(
            f"/organizations/{org.id}/workflows/{self.workflow_id}/versions",
            headers=org.headers["editor"],
            json={"definition": definition(self.agent_version_id, self.connection_id)},
        )
        assert v.status_code == 201, v.text
        self.version_id: str = v.json()["id"]

    def export(self, role: str = "editor", **params: Any) -> Any:  # noqa: ANN401
        return self.client.get(
            f"/organizations/{self.org.id}/workflows/{self.workflow_id}/export",
            headers=self.org.headers[role],
            params=params,
        )


def import_url(org: Org, project_id: str) -> str:
    return f"/organizations/{org.id}/projects/{project_id}/imports"


def post_bundle(
    client: TestClient,
    org: Org,
    project_id: str,
    body: bytes | dict[str, Any],
    role: str = "editor",
) -> Any:  # noqa: ANN401
    raw = body if isinstance(body, bytes) else json.dumps(body).encode()
    return client.post(
        import_url(org, project_id),
        headers={**org.headers[role], "content-type": "application/json"},
        content=raw,
    )


def resealed(bundle: dict[str, Any]) -> dict[str, Any]:
    """The Bundle with a freshly computed hash (anyone can do this: there is no signing)."""
    return seal({k: v for k, v in bundle.items() if k != "integrity"})
