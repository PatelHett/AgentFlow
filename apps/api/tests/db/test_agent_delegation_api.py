"""ADR-025 over HTTP: delegation validation at save time and publish time (the run-time
behaviour is covered in apps/worker/tests/test_agent_delegation.py)."""

from typing import Any

import pytest
from agent_helpers import SAFE_TOOL, SENSITIVE_TOOL, create, grant, publish, save
from agent_helpers import agent_url as _u
from fastapi.testclient import TestClient
from integration_helpers import Org

pytestmark = pytest.mark.usefixtures("agent_resolver")

PRIVATE, EGRESS = "mailbox.read", "web.search"
FLAT = {"max_tool_calls": 5, "max_retries": 2, "timeout_seconds": 120, "delegation_depth": 0}


def published(client: TestClient, org: Org, name: str, **changes: Any) -> str:  # noqa: ANN401
    """Create and publish an Agent; returns its Agent Version id."""
    agent = create(client, org, name=name, **changes)
    response = publish(client, org, agent["id"])
    assert response.status_code == 201, response.text
    return str(response.json()["id"])


def test_a_supervisor_lists_published_delegates_and_publishes(
    client: TestClient, build_org: Org
) -> None:
    researcher = published(client, build_org, "researcher")
    supervisor = create(client, build_org, name="supervisor", delegates=[researcher])

    response = publish(client, build_org, supervisor["id"])

    assert response.status_code == 201, response.text
    assert response.json()["config"]["delegates"] == [researcher]
    assert response.json()["warnings"] == []


def test_depth_three_is_rejected_and_depth_zero_takes_no_delegates(
    client: TestClient, build_org: Org
) -> None:
    researcher = published(client, build_org, "researcher")
    too_deep = client.post(
        _u(build_org),
        headers=build_org.headers["editor"],
        json={
            "name": "deep",
            "system_prompt": "x",
            "model": "gpt-4o-mini",
            "limits": {"delegation_depth": 3},
            "delegates": [researcher],
        },
    )
    assert too_deep.status_code == 422

    flat = create(client, build_org, name="flat", delegates=[researcher], limits=FLAT)
    refused = publish(client, build_org, flat["id"])
    assert refused.status_code == 422
    assert refused.json()["code"] == "DELEGATES_WITH_DEPTH_ZERO"


def test_self_delegation_is_refused_when_the_draft_is_saved(
    client: TestClient, build_org: Org
) -> None:
    agent = create(client, build_org, name="loner")
    first = publish(client, build_org, agent["id"]).json()
    current = client.get(_u(build_org, f"/{agent['id']}"), headers=build_org.headers["viewer"])

    saved = save(client, build_org, current.json(), delegates=[first["id"]])

    assert saved.status_code == 422  # a version of the same Agent


def test_a_cycle_across_agents_is_refused_at_publish(client: TestClient, build_org: Org) -> None:
    a = create(client, build_org, name="alpha")
    a_v1 = publish(client, build_org, a["id"]).json()["id"]
    b_v1 = published(client, build_org, "beta", delegates=[a_v1])  # beta -> alpha
    a_now = client.get(_u(build_org, f"/{a['id']}"), headers=build_org.headers["viewer"]).json()
    assert save(client, build_org, a_now, delegates=[b_v1]).status_code == 200  # alpha -> beta

    refused = publish(client, build_org, a["id"])

    assert refused.status_code == 422
    assert refused.json()["code"] == "DELEGATION_CYCLE"


def test_unknown_and_archived_delegates_are_refused(client: TestClient, build_org: Org) -> None:
    unknown = client.post(
        _u(build_org),
        headers=build_org.headers["editor"],
        json={
            "name": "x",
            "system_prompt": "x",
            "model": "gpt-4o-mini",
            "delegates": ["00000000-0000-0000-0000-000000000099"],
        },
    )
    assert unknown.status_code == 422  # must exist in this organization

    gone = create(client, build_org, name="gone")
    gone_v1 = publish(client, build_org, gone["id"]).json()["id"]
    supervisor = create(client, build_org, name="supervisor", delegates=[gone_v1])
    client.post(_u(build_org, f"/{gone['id']}/archive"), headers=build_org.headers["editor"])

    refused = publish(client, build_org, supervisor["id"])

    assert refused.status_code == 422
    assert refused.json()["code"] == "DELEGATE_ARCHIVED"


def test_a_delegate_tool_that_is_no_longer_granted_is_a_warning(
    client: TestClient, build_org: Org
) -> None:
    grant(client, build_org, SAFE_TOOL)
    worker_v1 = published(client, build_org, "worker", allowed_tools=[SAFE_TOOL])
    revoked = client.delete(
        f"/organizations/{build_org.id}/tools/{SAFE_TOOL}", headers=build_org.headers["admin"]
    )
    assert revoked.status_code in (200, 204)
    supervisor = create(client, build_org, name="supervisor", delegates=[worker_v1])

    response = publish(client, build_org, supervisor["id"])

    assert response.status_code == 201
    assert response.json()["warnings"] == [f"DELEGATE_TOOL_NOT_GRANTED: worker uses {SAFE_TOOL}"]


def test_an_autonomous_supervisor_delegates_only_to_autonomous_non_sensitive_agents(
    client: TestClient, build_org: Org
) -> None:
    grant(client, build_org, SENSITIVE_TOOL)
    grant(client, build_org, SAFE_TOOL)
    risky = published(client, build_org, "risky", allowed_tools=[SENSITIVE_TOOL])
    calm = published(
        client, build_org, "calm", allowed_tools=[SAFE_TOOL], execution_mode="autonomous"
    )
    wary = published(client, build_org, "wary", allowed_tools=[SAFE_TOOL])  # Approval mode

    for name, delegate in (("auto-1", risky), ("auto-2", wary)):
        agent = create(
            client, build_org, name=name, execution_mode="autonomous", delegates=[delegate]
        )
        refused = publish(client, build_org, agent["id"])
        assert refused.status_code == 422, name
        assert refused.json()["code"] == "SENSITIVE_DELEGATE_IN_AUTONOMOUS_MODE"
    fine = create(client, build_org, name="auto-3", execution_mode="autonomous", delegates=[calm])
    assert publish(client, build_org, fine["id"]).status_code == 201


def test_the_separation_rule_applies_across_the_delegation_chain(
    client: TestClient, build_org: Org
) -> None:
    grant(client, build_org, PRIVATE)
    grant(client, build_org, EGRESS)
    reader = published(client, build_org, "reader", allowed_tools=[PRIVATE])
    sender = create(client, build_org, name="sender", allowed_tools=[EGRESS], delegates=[reader])

    refused = publish(client, build_org, sender["id"])

    assert refused.status_code == 422
    assert refused.json()["code"] == "SEPARATION_CHECK_FAILED"
    assert set(refused.json()["tools"]) == {PRIVATE, EGRESS}
