"""Helpers shared by the ADR-020 agent tests."""

from typing import Any

from fastapi.testclient import TestClient
from integration_helpers import Org

SAFE_TOOL = "text.transform"  # no side effects
SENSITIVE_TOOL = "http.request"  # may send: needs an approval


def agent_url(org: Org, suffix: str = "") -> str:
    return f"/organizations/{org.id}/agents{suffix}"


def config(**changes: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "name": "Support triage",
        "description": "Sorts incoming mail",
        "system_prompt": "You sort mail.",
        "provider": "openai",
        "model": "gpt-4o-mini",
        "temperature": 0.2,
        "allowed_tools": [],
        "limits": {"max_tool_calls": 5, "max_retries": 2, "timeout_seconds": 120},
        "execution_mode": "approval",
    }
    return {**base, **changes}


def create(client: TestClient, org: Org, role: str = "editor", **changes: Any) -> dict[str, Any]:
    response = client.post(agent_url(org), headers=org.headers[role], json=config(**changes))
    assert response.status_code == 201, response.text
    body: dict[str, Any] = response.json()
    return body


def save(
    client: TestClient, org: Org, agent: dict[str, Any], role: str = "editor", **changes: Any
) -> Any:  # noqa: ANN401
    body = {**agent["draft"], **changes}
    return client.patch(
        agent_url(org, f"/{agent['id']}/draft"),
        headers={**org.headers[role], "If-Match": str(agent["revision"])},
        json=body,
    )


def publish(
    client: TestClient, org: Org, agent_id: str, role: str = "editor", note: str | None = None
) -> Any:  # noqa: ANN401
    return client.post(
        agent_url(org, f"/{agent_id}/publish"),
        headers=org.headers[role],
        json={"change_note": note},
    )


def grant(client: TestClient, org: Org, tool: str) -> None:
    assert (
        client.put(
            f"/organizations/{org.id}/tools/{tool}", headers=org.headers["admin"]
        ).status_code
        == 200
    )
