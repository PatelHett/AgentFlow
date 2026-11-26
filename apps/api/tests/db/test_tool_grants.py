"""Seam 2 (ADR-012): organization-level tool grants over HTTP, isolation, roles, audit."""

import uuid
from typing import Any

import pytest
from db_support import Builder
from fastapi.testclient import TestClient
from integration_helpers import Org, make_org
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

TOOL = "text.transform"


def _u(org: Org, suffix: str) -> str:
    return f"/organizations/{org.id}{suffix}"


def _tools(client: TestClient, org: Org, role: str = "viewer") -> dict[str, dict[str, Any]]:
    response = client.get(_u(org, "/tools"), headers=org.headers[role])
    assert response.status_code == 200, response.text
    return {tool["name"]: tool for tool in response.json()}


def test_every_member_sees_the_catalogue_and_nothing_is_enabled_by_default(
    client: TestClient, build_org: Org
) -> None:
    catalogue = _tools(client, build_org, "viewer")

    assert {"http.request", "email.search", "email.summarize", TOOL} <= set(catalogue)
    assert not any(tool["enabled"] for tool in catalogue.values())
    assert catalogue["http.request"]["idempotent"] is True
    assert catalogue["email.search"]["connection_kind"] == "mail"


def test_the_catalogue_describes_every_tool_by_its_ports_so_the_editor_can_offer_presets(
    client: TestClient, build_org: Org
) -> None:
    """ADR-019: a Preset is derived from the catalogue (input and output schema); a tool added
    to the registry needs nothing else to appear in the editor."""
    catalogue = _tools(client, build_org, "viewer")

    mailbox = catalogue["mailbox.read"]
    assert mailbox["side_effects"] == "read"
    assert mailbox["connection_kind"] == "mail"
    assert mailbox["input_schema"]["properties"]["limit"]["maximum"] == 50
    assert "messages" in mailbox["output_schema"]["properties"]
    assert all("output_schema" in tool for tool in catalogue.values())


@pytest.mark.parametrize("role", ["owner", "admin"])
def test_admins_enable_and_disable_tools(client: TestClient, build_org: Org, role: str) -> None:
    enabled = client.put(_u(build_org, f"/tools/{TOOL}"), headers=build_org.headers[role])

    assert enabled.status_code == 200
    assert _tools(client, build_org)[TOOL]["enabled"] is True

    again = client.put(_u(build_org, f"/tools/{TOOL}"), headers=build_org.headers[role])
    assert again.status_code == 200  # idempotent

    disabled = client.delete(_u(build_org, f"/tools/{TOOL}"), headers=build_org.headers[role])
    assert disabled.status_code == 204
    assert _tools(client, build_org)[TOOL]["enabled"] is False


@pytest.mark.parametrize("role", ["editor", "viewer"])
def test_only_admins_may_change_grants(client: TestClient, build_org: Org, role: str) -> None:
    put = client.put(_u(build_org, f"/tools/{TOOL}"), headers=build_org.headers[role])
    delete = client.delete(_u(build_org, f"/tools/{TOOL}"), headers=build_org.headers[role])

    assert (put.status_code, delete.status_code) == (403, 403)
    assert _tools(client, build_org)[TOOL]["enabled"] is False


def test_an_unregistered_tool_cannot_be_enabled(client: TestClient, build_org: Org) -> None:
    response = client.put(_u(build_org, "/tools/shell.exec"), headers=build_org.headers["admin"])

    assert response.status_code == 404


def test_grants_do_not_leak_across_organizations(client: TestClient, build: Builder) -> None:
    org_a, org_b = make_org(client, build, "a"), make_org(client, build, "b")
    client.put(_u(org_a, f"/tools/{TOOL}"), headers=org_a.headers["admin"])

    assert _tools(client, org_a)[TOOL]["enabled"] is True
    assert _tools(client, org_b)[TOOL]["enabled"] is False
    # a member of A can neither read nor change B's grants
    assert client.get(_u(org_b, "/tools"), headers=org_a.headers["admin"]).status_code == 404
    assert (
        client.put(_u(org_b, f"/tools/{TOOL}"), headers=org_a.headers["admin"]).status_code == 404
    )


def test_granting_and_revoking_are_audited(
    client: TestClient, build_org: Org, session: Session
) -> None:
    client.put(_u(build_org, f"/tools/{TOOL}"), headers=build_org.headers["admin"])
    client.delete(_u(build_org, f"/tools/{TOOL}"), headers=build_org.headers["admin"])

    rows = session.execute(
        text(
            "select action, details from audit_logs where action like 'tool.%' order by created_at"
        )
    ).all()

    assert [r.action for r in rows] == ["tool.enabled", "tool.disabled"]
    assert all(r.details["tool"] == TOOL for r in rows)


def test_the_validate_endpoint_knows_tools_and_grants(client: TestClient, build_org: Org) -> None:
    build_org_project = client.post(
        _u(build_org, "/projects"), headers=build_org.headers["editor"], json={"name": "p"}
    ).json()["id"]
    workflow = client.post(
        _u(build_org, "/workflows"),
        headers=build_org.headers["editor"],
        json={"project_id": build_org_project, "name": "w"},
    ).json()["id"]
    node = {
        "metadata": {"label": "n", "description": None, "position": {"x": 0, "y": 0}},
        "execution": {"timeout_seconds": None, "max_attempts": 1, "retry_backoff_seconds": 0},
        "inputs": [],
        "outputs": [],
    }
    definition = {
        "schema_version": "1.0",
        "nodes": [
            {**node, "id": "start", "type": "trigger.manual", "category": "trigger", "config": {}},
            {
                **node,
                "id": "t",
                "type": "action.tool",
                "category": "action",
                "config": {"tool": TOOL, "arguments": {"text": "x", "operation": "trim"}},
            },
        ],
        "edges": [{"id": "e", "source": "start", "target": "t", "source_handle": None}],
    }
    url = _u(build_org, f"/workflows/{workflow}/validate")

    before = client.post(url, headers=build_org.headers["viewer"], json={"definition": definition})
    client.put(_u(build_org, f"/tools/{TOOL}"), headers=build_org.headers["admin"])
    after = client.post(url, headers=build_org.headers["viewer"], json={"definition": definition})

    assert [i["code"] for i in before.json()["issues"]] == ["MISSING_PERMISSION"]
    assert after.json()["valid"] is True


# --- database level ----------------------------------------------------------------------------


def test_one_grant_per_organization_and_tool(session: Session, build: Builder) -> None:
    org, user = build.org(), build.user()
    insert = text(
        "insert into organization_tool_grants (organization_id, tool_name, granted_by_id) "
        "values (:org, :tool, :user)"
    )
    session.execute(insert, {"org": org, "tool": TOOL, "user": user})

    with pytest.raises(IntegrityError, match="unique"):
        session.execute(insert, {"org": org, "tool": TOOL, "user": user})


def test_idempotency_records_are_unique_per_organization_tool_and_key(
    session: Session, build: Builder
) -> None:
    org_a, org_b = build.org(), build.org()
    insert = text(
        "insert into tool_idempotency_records "
        "(organization_id, tool_name, idempotency_key, request_hash, result) "
        "values (:org, 'http.request', 'k', 'h', '{}'::jsonb)"
    )
    session.execute(insert, {"org": org_a})
    session.execute(insert, {"org": org_b})  # same key, other organization: fine

    with pytest.raises(IntegrityError, match="unique"):
        session.execute(insert, {"org": org_a})


def test_grants_reference_only_real_organizations(session: Session, build: Builder) -> None:
    user = build.user()

    with pytest.raises(IntegrityError, match="foreign key"):
        session.execute(
            text(
                "insert into organization_tool_grants (organization_id, tool_name, granted_by_id) "
                "values (:org, :tool, :user)"
            ),
            {"org": uuid.uuid4(), "tool": TOOL, "user": user},
        )
