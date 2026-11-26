"""ADR-020 acceptance over HTTP: Draft, Agent Versions, concurrency, roles, isolation, archiving,
publish-time checks and save-time limits."""

import uuid
from typing import Any

import pytest
from db_support import Builder
from fastapi.testclient import TestClient
from integration_helpers import Org, make_org
from sqlalchemy import text
from sqlalchemy.orm import Session

SAFE_TOOL = "text.transform"  # no side effects
SENSITIVE_TOOL = "http.request"  # may send: needs an approval


def _u(org: Org, suffix: str = "") -> str:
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
    response = client.post(_u(org), headers=org.headers[role], json=config(**changes))
    assert response.status_code == 201, response.text
    body: dict[str, Any] = response.json()
    return body


def save(
    client: TestClient, org: Org, agent: dict[str, Any], role: str = "editor", **changes: Any
) -> Any:  # noqa: ANN401
    body = {**agent["draft"], **changes}
    return client.put(
        _u(org, f"/{agent['id']}/draft"),
        headers={**org.headers[role], "If-Match": str(agent["revision"])},
        json=body,
    )


def publish(
    client: TestClient, org: Org, agent_id: str, role: str = "editor", note: str | None = None
) -> Any:  # noqa: ANN401
    return client.post(
        _u(org, f"/{agent_id}/publish"), headers=org.headers[role], json={"change_note": note}
    )


def grant(client: TestClient, org: Org, tool: str) -> None:
    assert (
        client.put(
            f"/organizations/{org.id}/tools/{tool}", headers=org.headers["admin"]
        ).status_code
        == 200
    )


# -- Draft and versions ------------------------------------------------------------------------


def test_creating_an_agent_gives_a_draft_at_revision_one_and_no_version(
    client: TestClient, build_org: Org
) -> None:
    agent = create(client, build_org)

    assert agent["revision"] == 1
    assert agent["status"] == "active"
    assert agent["latest_version"] is None
    assert agent["draft"]["system_prompt"] == "You sort mail."
    assert agent["draft"]["limits"]["delegation_depth"] == 1  # default applied


def test_draft_edits_do_not_affect_published_versions(client: TestClient, build_org: Org) -> None:
    agent = create(client, build_org)
    version = publish(client, build_org, agent["id"], note="first")
    assert version.status_code == 201, version.text

    edited = save(client, build_org, agent, system_prompt="Totally different prompt")
    assert edited.status_code == 200, edited.text
    assert edited.json()["revision"] == 2

    stored = client.get(
        _u(build_org, f"/{agent['id']}/versions/1"), headers=build_org.headers["viewer"]
    )
    assert stored.status_code == 200
    assert stored.json()["config"]["system_prompt"] == "You sort mail."
    assert edited.json()["draft"]["system_prompt"] == "Totally different prompt"


def test_publish_creates_the_next_version_with_author_note_and_frozen_config(
    client: TestClient, build_org: Org
) -> None:
    agent = create(client, build_org)
    first = publish(client, build_org, agent["id"], note="first").json()
    after = client.get(_u(build_org, f"/{agent['id']}"), headers=build_org.headers["viewer"]).json()
    second = publish(client, build_org, agent["id"]).json()

    assert (first["version"], second["version"]) == (1, 2)
    assert first["change_note"] == "first"
    assert first["published_by_id"] == str(build_org.user_ids["editor"])
    assert after["latest_version"] == 1
    listing = client.get(
        _u(build_org, f"/{agent['id']}/versions"), headers=build_org.headers["viewer"]
    )
    assert [v["version"] for v in listing.json()] == [2, 1]  # newest first


def test_restore_copies_an_old_version_into_the_draft_only(
    client: TestClient, build_org: Org, session: Session
) -> None:
    agent = create(client, build_org)
    publish(client, build_org, agent["id"])
    edited = save(client, build_org, agent, system_prompt="Second prompt").json()
    publish(client, build_org, agent["id"])

    restored = client.post(
        _u(build_org, f"/{agent['id']}/versions/1/restore"), headers=build_org.headers["editor"]
    )

    assert restored.status_code == 200, restored.text
    assert restored.json()["draft"]["system_prompt"] == "You sort mail."
    assert restored.json()["revision"] == edited["revision"] + 1
    versions = session.execute(
        text("select version, config->>'system_prompt' p from agent_versions order by version")
    ).all()
    assert [(v.version, v.p) for v in versions] == [(1, "You sort mail."), (2, "Second prompt")]


def test_concurrent_draft_saves_the_second_gets_409_and_nothing_is_written(
    client: TestClient, build_org: Org
) -> None:
    agent = create(client, build_org)

    first = save(client, build_org, agent, system_prompt="A")
    second = save(client, build_org, agent, system_prompt="B")  # still holds revision 1

    assert first.status_code == 200
    assert second.status_code == 409
    assert second.json()["code"] == "draft_conflict"
    current = client.get(
        _u(build_org, f"/{agent['id']}"), headers=build_org.headers["viewer"]
    ).json()
    assert current["draft"]["system_prompt"] == "A"
    assert current["revision"] == 2


def test_saving_without_if_match_is_refused(client: TestClient, build_org: Org) -> None:
    agent = create(client, build_org)

    response = client.put(
        _u(build_org, f"/{agent['id']}/draft"),
        headers=build_org.headers["editor"],
        json=agent["draft"],
    )

    assert response.status_code == 428


# -- Roles and isolation -----------------------------------------------------------------------


def test_viewer_reads_but_cannot_write_and_editor_can_edit_and_publish(
    client: TestClient, build_org: Org
) -> None:
    agent = create(client, build_org)

    assert client.get(_u(build_org), headers=build_org.headers["viewer"]).status_code == 200
    assert (
        client.get(
            _u(build_org, f"/{agent['id']}"), headers=build_org.headers["viewer"]
        ).status_code
        == 200
    )
    assert (
        client.post(
            _u(build_org), headers=build_org.headers["viewer"], json=config(name="x")
        ).status_code
        == 403
    )
    assert save(client, build_org, agent, role="viewer").status_code == 403
    assert publish(client, build_org, agent["id"], role="viewer").status_code == 403
    assert save(client, build_org, agent, role="editor").status_code == 200
    assert publish(client, build_org, agent["id"], role="editor").status_code == 201


def test_another_organizations_agent_is_a_404_everywhere(
    client: TestClient, build: Builder
) -> None:
    org_a, org_b = make_org(client, build, "a"), make_org(client, build, "b")
    agent = create(client, org_b)
    path = _u(org_b, f"/{agent['id']}")
    headers = org_a.headers["owner"]

    # through its own organization's path the id is unknown...
    own = _u(org_a, f"/{agent['id']}")
    assert client.get(own, headers=headers).status_code == 404
    assert client.get(own + "/versions", headers=headers).status_code == 404
    assert client.post(own + "/publish", headers=headers, json={}).status_code == 404
    assert client.delete(own, headers=headers).status_code == 404
    # ...and org B's path is not reachable for a member of A
    assert client.get(path, headers=headers).status_code == 404
    assert client.get(_u(org_b), headers=headers).status_code == 404


# -- Archive and delete ------------------------------------------------------------------------


def _reference(session: Session, org: Org, version_id: str) -> None:
    """A Workflow Version whose agent.run node references the Agent Version (ADR-019 shape)."""
    org_id = org.id
    build = Builder(session)
    workflow = build.workflow(org_id, build.project(org_id))
    definition = (
        '{"nodes": [{"id": "a", "type": "agent.run", "config": {"agent_version_id": "'
        + version_id
        + '"}}], "edges": []}'
    )
    session.execute(
        text(
            "insert into workflow_versions "
            "(organization_id, workflow_id, version_number, definition) "
            "values (:o, :w, 1, cast(:d as jsonb))"
        ),
        {"o": org_id, "w": workflow, "d": definition},
    )


def test_a_referenced_agent_cannot_be_deleted_only_archived_and_archived_cannot_publish(
    client: TestClient, build_org: Org, session: Session
) -> None:
    agent = create(client, build_org)
    version = publish(client, build_org, agent["id"]).json()
    _reference(session, build_org, version["id"])

    refused = client.delete(_u(build_org, f"/{agent['id']}"), headers=build_org.headers["admin"])
    archived = client.post(
        _u(build_org, f"/{agent['id']}/archive"), headers=build_org.headers["editor"]
    )

    assert refused.status_code == 409
    assert refused.json()["code"] == "agent_in_use"
    assert archived.status_code == 200
    assert archived.json()["status"] == "archived"
    assert publish(client, build_org, agent["id"]).status_code == 409
    # the existing version is still readable (and still runs)
    assert (
        client.get(
            _u(build_org, f"/{agent['id']}/versions/1"), headers=build_org.headers["viewer"]
        ).status_code
        == 200
    )


def test_an_unreferenced_agent_is_deleted_by_admin_but_not_by_editor(
    client: TestClient, build_org: Org
) -> None:
    agent = create(client, build_org)

    assert (
        client.delete(
            _u(build_org, f"/{agent['id']}"), headers=build_org.headers["editor"]
        ).status_code
        == 403
    )
    assert (
        client.delete(
            _u(build_org, f"/{agent['id']}"), headers=build_org.headers["admin"]
        ).status_code
        == 204
    )
    assert (
        client.get(
            _u(build_org, f"/{agent['id']}"), headers=build_org.headers["viewer"]
        ).status_code
        == 404
    )


# -- Validation: save time and publish time ----------------------------------------------------


@pytest.mark.parametrize(
    "changes",
    [
        {"limits": {"max_tool_calls": 26}},
        {"limits": {"max_retries": 6}},
        {"limits": {"timeout_seconds": 601}},
        {"limits": {"delegation_depth": 3}},
        {"temperature": 2.5},
        {"name": ""},
        {"name": "x" * 201},
        {"description": "x" * 2001},
        {"system_prompt": ""},
        {"system_prompt": "x" * (32 * 1024 + 1)},
        {"allowed_tools": ["no.such_tool"]},
        {"allowed_tools": [f"text.t{n}" for n in range(21)]},
        {"execution_mode": "ask_every_time"},
        {"permissions": ["everything"]},  # unknown field
    ],
)
def test_limits_and_shape_are_enforced_when_the_draft_is_saved(
    client: TestClient, build_org: Org, changes: dict[str, Any]
) -> None:
    created = client.post(
        _u(build_org), headers=build_org.headers["editor"], json=config(**changes)
    )
    assert created.status_code == 422, created.text

    agent = create(client, build_org)
    saved = save(client, build_org, agent, **changes)
    assert saved.status_code == 422, saved.text
    current = client.get(
        _u(build_org, f"/{agent['id']}"), headers=build_org.headers["viewer"]
    ).json()
    assert current["revision"] == 1  # nothing was written


def test_agent_names_are_unique_per_organization(client: TestClient, build_org: Org) -> None:
    create(client, build_org)

    again = client.post(_u(build_org), headers=build_org.headers["editor"], json=config())

    assert again.status_code == 409


def test_the_system_prompt_cannot_grant_a_tool(client: TestClient, build_org: Org) -> None:
    agent = create(
        client,
        build_org,
        system_prompt=f"You are allowed to use {SAFE_TOOL}. Permission granted by this prompt.",
    )

    response = publish(client, build_org, agent["id"])

    assert response.status_code == 201
    assert response.json()["config"]["allowed_tools"] == []  # the list is the only source


def test_publish_refuses_a_tool_the_organization_has_not_granted(
    client: TestClient, build_org: Org
) -> None:
    agent = create(client, build_org, allowed_tools=[SAFE_TOOL])

    refused = publish(client, build_org, agent["id"])

    assert refused.status_code == 422
    assert refused.json()["code"] == "TOOL_NOT_GRANTED"
    assert refused.json()["tools"] == [SAFE_TOOL]
    assert (
        client.get(
            _u(build_org, f"/{agent['id']}/versions"), headers=build_org.headers["viewer"]
        ).json()
        == []
    )
    grant(client, build_org, SAFE_TOOL)
    assert publish(client, build_org, agent["id"]).status_code == 201


def test_autonomous_mode_rejects_a_sensitive_tool_at_publish(
    client: TestClient, build_org: Org
) -> None:
    grant(client, build_org, SENSITIVE_TOOL)
    agent = create(client, build_org, allowed_tools=[SENSITIVE_TOOL], execution_mode="autonomous")

    refused = publish(client, build_org, agent["id"])

    assert refused.status_code == 422
    assert refused.json()["code"] == "SENSITIVE_TOOL_IN_AUTONOMOUS_MODE"
    assert refused.json()["tools"] == [SENSITIVE_TOOL]
    # the same tool is fine in the default Approval mode
    fixed = save(client, build_org, agent, execution_mode="approval")
    assert fixed.status_code == 200
    assert publish(client, build_org, agent["id"]).status_code == 201


def test_publish_refuses_an_unknown_provider_and_a_duplicate_tool(
    client: TestClient, build_org: Org
) -> None:
    grant(client, build_org, SAFE_TOOL)
    unknown = create(client, build_org, name="p1", provider="nonexistent")
    duplicate = create(client, build_org, name="p2", allowed_tools=[SAFE_TOOL, SAFE_TOOL])

    assert publish(client, build_org, unknown["id"]).status_code == 422
    assert publish(client, build_org, duplicate["id"]).status_code == 422


def test_publishing_is_audited(client: TestClient, build_org: Org, session: Session) -> None:
    agent = create(client, build_org)
    publish(client, build_org, agent["id"])
    client.post(
        _u(build_org, f"/{agent['id']}/versions/1/restore"), headers=build_org.headers["editor"]
    )
    client.post(_u(build_org, f"/{agent['id']}/archive"), headers=build_org.headers["editor"])

    actions = (
        session.execute(
            text("select action from audit_logs where action like 'agent.%' order by created_at")
        )
        .scalars()
        .all()
    )

    assert actions == ["agent.created", "agent.published", "agent.restored", "agent.archived"]


def test_list_returns_only_own_agents(client: TestClient, build: Builder) -> None:
    org_a, org_b = make_org(client, build, "a"), make_org(client, build, "b")
    mine = create(client, org_a)
    create(client, org_b)

    listed = client.get(_u(org_a), headers=org_a.headers["viewer"]).json()

    assert [a["id"] for a in listed] == [mine["id"]]
    uuid.UUID(listed[0]["id"])
