"""ADR-030 acceptance: export."""

import json

import pytest
from bundle_helpers import Fixture
from fastapi.testclient import TestClient
from integration_helpers import Org

pytestmark = pytest.mark.usefixtures("agent_resolver")


def test_an_exported_bundle_has_no_connection_secret_memory_or_organization_id(
    client: TestClient, build_org: Org
) -> None:
    fx = Fixture(client, build_org)

    response = fx.export()

    assert response.status_code == 200, response.text
    bundle = response.json()
    text = json.dumps(bundle)
    for forbidden in (
        fx.connection_id,
        str(build_org.id),
        fx.project_id,
        fx.workflow_id,
        fx.agent_version_id,
        fx.agent["id"],
        *map(str, build_org.user_ids.values()),
    ):
        assert forbidden not in text
    node = next(n for n in bundle["workflow"]["definition"]["nodes"] if n["id"] == "read")
    assert node["config"]["connection_id"] is None
    assert bundle["tools"] == ["mailbox.read"]
    assert bundle["agents"][0]["key"] == "summarizer-a"
    run = next(n for n in bundle["workflow"]["definition"]["nodes"] if n["id"] == "sum")
    assert run["config"]["agent_key"] == "summarizer-a"
    assert "agent_version_id" not in run["config"]
    assert bundle["integrity"]["algorithm"] == "sha256"
