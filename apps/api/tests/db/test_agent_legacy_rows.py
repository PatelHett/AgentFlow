"""ADR-020 migration: ``agent_definitions`` rows that existed before (never referenced, config in
the old free-form shape) stay listable and editable; they just cannot be published until valid."""

import pytest
from agent_helpers import agent_url, config, publish
from db_support import Builder
from fastapi.testclient import TestClient
from integration_helpers import Org

pytestmark = pytest.mark.usefixtures("agent_resolver")


def test_a_pre_adr_020_row_is_listed_and_editable_but_not_publishable(
    client: TestClient, build_org: Org, build: Builder
) -> None:
    legacy = str(build.agent(build_org.id, "Legacy agent"))  # config: {"model": "gpt"}

    listed = client.get(agent_url(build_org), headers=build_org.headers["viewer"])
    assert listed.status_code == 200, listed.text
    row = next(a for a in listed.json() if a["id"] == legacy)
    assert (row["name"], row["revision"], row["status"]) == ("Legacy agent", 1, "active")
    assert row["draft"]["model"] == "gpt"
    assert row["draft"]["system_prompt"] == ""  # missing in the old shape: shown empty

    refused = publish(client, build_org, legacy)
    assert refused.status_code == 422  # not a valid Draft yet

    fixed = client.patch(
        agent_url(build_org, f"/{legacy}/draft"),
        headers={**build_org.headers["editor"], "If-Match": "1"},
        json=config(name="Legacy agent", system_prompt="Now valid."),
    )
    assert fixed.status_code == 200, fixed.text
    assert publish(client, build_org, legacy).status_code == 201
