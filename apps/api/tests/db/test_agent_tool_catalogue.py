"""ADR-020: the tool catalogue carries the backend's own definition of a Sensitive Tool, so the
Agent page's sensitivity indicator can never disagree with what the backend enforces."""

from agent_helpers import SAFE_TOOL, SENSITIVE_TOOL
from fastapi.testclient import TestClient
from integration_helpers import Org


def test_the_tool_catalogue_tells_the_ui_which_tools_are_sensitive(
    client: TestClient, build_org: Org
) -> None:
    response = client.get(
        f"/organizations/{build_org.id}/tools", headers=build_org.headers["viewer"]
    )

    sensitivity = {t["name"]: t["sensitive"] for t in response.json()}
    assert sensitivity[SENSITIVE_TOOL] is True  # http.request: may send (per-input predicate)
    assert sensitivity[SAFE_TOOL] is False
    assert sensitivity["email.search"] is False  # reads only
