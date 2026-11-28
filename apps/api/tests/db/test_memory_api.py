"""ADR-026 over HTTP: users view and delete their own entries, admins everything, the organization
switch, isolation (a 404), audit. Rows are created with SQL: only the Tools write memory."""

import json
import uuid

from db_support import Builder
from fastapi.testclient import TestClient
from integration_helpers import Org, make_org
from sqlalchemy import text
from sqlalchemy.orm import Session

PROVENANCE = {
    "execution_id": None,
    "step_id": "n1",
    "source_labels": ["web"],
    "written_by": "agent",
}


def _u(org: Org, suffix: str = "") -> str:
    return f"/organizations/{org.id}/memory{suffix}"


def _entry(
    session: Session,
    org: uuid.UUID,
    key: str,
    *,
    user: uuid.UUID | None = None,
    namespace: str = "prefs",
    value: str = "a value",
    days: int = 30,
) -> uuid.UUID:
    return uuid.UUID(
        str(
            session.execute(
                text(
                    "insert into memory_entries (organization_id, scope, user_id, namespace, key, "
                    "value, provenance, expires_at) values (:o, 'persistent', :u, :n, :k, :v, "
                    "cast(:p as jsonb), clock_timestamp() + make_interval(days => :d)) returning id"
                ),
                {
                    "o": org,
                    "u": user,
                    "n": namespace,
                    "k": key,
                    "v": value,
                    "p": json.dumps(PROVENANCE),
                    "d": days,
                },
            ).scalar_one()
        )
    )


def _keys(client: TestClient, org: Org, role: str, query: str = "") -> list[str]:
    response = client.get(_u(org) + query, headers=org.headers[role])
    assert response.status_code == 200, response.text
    return [item["key"] for item in response.json()["items"]]


def _audit_actions(session: Session, org: uuid.UUID) -> list[str]:
    rows = session.execute(
        text("select action from audit_logs where organization_id = :o order by created_at"),
        {"o": org},
    )
    return [r[0] for r in rows]


def test_members_see_organization_entries_and_their_own_but_not_other_members_entries(
    client: TestClient, build_org: Org, session: Session
) -> None:
    org = build_org
    _entry(session, org.id, "shared")
    _entry(session, org.id, "editor-private", user=org.user_ids["editor"])
    _entry(session, org.id, "viewer-private", user=org.user_ids["viewer"])

    assert sorted(_keys(client, org, "editor")) == ["editor-private", "shared"]
    assert sorted(_keys(client, org, "viewer")) == ["shared", "viewer-private"]
    assert sorted(_keys(client, org, "admin")) == ["editor-private", "shared", "viewer-private"]


def test_the_list_has_metadata_provenance_filters_and_cursor_pagination(
    client: TestClient, build_org: Org, session: Session
) -> None:
    org = build_org
    for n in range(5):
        _entry(session, org.id, f"k{n}", namespace="a" if n < 3 else "b", value="secret-" * 10)

    page = client.get(_u(org, "?limit=2"), headers=org.headers["admin"]).json()
    rest = client.get(
        _u(org, f"?limit=10&cursor={page['next_cursor']}"), headers=org.headers["admin"]
    ).json()

    assert len(page["items"]) == 2 and len(rest["items"]) == 3 and rest["next_cursor"] is None
    item = page["items"][0]
    assert item["provenance"]["source_labels"] == ["web"]
    assert item["size"] == len("secret-" * 10)
    assert "value" not in item and "secret-" not in json.dumps(page)
    assert item["expires_at"] is not None
    assert sorted(_keys(client, org, "admin", "?namespace=b")) == ["k3", "k4"]
    assert _keys(client, org, "admin", "?scope=session") == []


def test_one_entry_returns_its_value_redacted_and_another_organizations_entry_is_a_404(
    client: TestClient, build_org: Org, session: Session, build: Builder
) -> None:
    org = build_org
    mine = _entry(session, org.id, "k", value="token is Bearer abcdef1234567890abcdef")
    other = make_org(client, build, "b")
    theirs = _entry(session, other.id, "k")

    got = client.get(_u(org, f"/{mine}"), headers=org.headers["viewer"])
    assert got.status_code == 200
    assert "abcdef1234567890abcdef" not in got.json()["value"]

    assert client.get(_u(org, f"/{theirs}"), headers=org.headers["admin"]).status_code == 404
    assert client.delete(_u(org, f"/{theirs}"), headers=org.headers["admin"]).status_code == 404
    assert client.get(_u(other, f"/{mine}"), headers=other.headers["owner"]).status_code == 404


def test_a_user_deletes_their_own_entries_admins_delete_any_and_each_deletion_is_audited(
    client: TestClient, build_org: Org, session: Session
) -> None:
    org = build_org
    own = _entry(session, org.id, "own", user=org.user_ids["editor"])
    shared = _entry(session, org.id, "shared")
    viewers = _entry(session, org.id, "viewers", user=org.user_ids["viewer"])

    assert client.delete(_u(org, f"/{own}"), headers=org.headers["editor"]).status_code == 204
    assert client.delete(_u(org, f"/{shared}"), headers=org.headers["editor"]).status_code == 403
    assert client.delete(_u(org, f"/{viewers}"), headers=org.headers["editor"]).status_code == 404
    assert client.delete(_u(org, f"/{shared}"), headers=org.headers["admin"]).status_code == 204
    assert client.delete(_u(org, f"/{viewers}"), headers=org.headers["owner"]).status_code == 204

    assert _audit_actions(session, org.id).count("memory.entry_deleted") == 3
    details = session.execute(
        text("select details from audit_logs where action = 'memory.entry_deleted' limit 1")
    ).scalar_one()
    assert "a value" not in json.dumps(details)  # never the value


def test_a_namespace_is_deleted_in_one_call_within_what_the_caller_may_delete(
    client: TestClient, build_org: Org, session: Session
) -> None:
    org = build_org
    _entry(session, org.id, "a", namespace="n")
    _entry(session, org.id, "b", namespace="n")
    _entry(session, org.id, "mine", namespace="n", user=org.user_ids["editor"])
    _entry(session, org.id, "other-ns", namespace="m")

    mine = client.delete(_u(org, "?namespace=n"), headers=org.headers["editor"])
    assert mine.status_code == 200 and mine.json() == {"deleted": 1}
    everything = client.delete(_u(org, "?namespace=n"), headers=org.headers["admin"])
    assert everything.json() == {"deleted": 2}
    assert _keys(client, org, "admin") == ["other-ns"]


def test_the_organization_switch_is_admin_only_defaults_off_and_keeps_entries_manageable(
    client: TestClient, build_org: Org, session: Session
) -> None:
    org = build_org
    assert client.get(_u(org, "/settings"), headers=org.headers["viewer"]).json() == {
        "memory_enabled": False,
        "retention_days": 90,
    }
    assert (
        client.put(
            _u(org, "/settings"), json={"memory_enabled": True}, headers=org.headers["editor"]
        ).status_code
        == 403
    )
    on = client.put(
        _u(org, "/settings"),
        json={"memory_enabled": True, "retention_days": 30},
        headers=org.headers["admin"],
    )
    assert on.json() == {"memory_enabled": True, "retention_days": 30}

    entry = _entry(session, org.id, "k")
    client.put(_u(org, "/settings"), json={"memory_enabled": False}, headers=org.headers["owner"])
    assert _keys(client, org, "viewer") == ["k"]  # still viewable while off
    assert client.delete(_u(org, f"/{entry}"), headers=org.headers["admin"]).status_code == 204
    assert "memory.settings_updated" in _audit_actions(session, org.id)


def test_the_memory_tools_are_in_the_catalogue_with_their_sensitivity(
    client: TestClient, build_org: Org
) -> None:
    catalogue = {
        t["name"]: t
        for t in client.get(
            f"/organizations/{build_org.id}/tools", headers=build_org.headers["viewer"]
        ).json()
    }

    assert {"memory.read", "memory.write", "memory.delete", "memory.list"} <= set(catalogue)
    assert catalogue["memory.write"]["sensitive"] is True
    assert catalogue["memory.delete"]["sensitive"] is True
    assert catalogue["memory.read"]["sensitive"] is False
    assert "scope" in catalogue["memory.write"]["input_schema"]["properties"]


def test_the_memory_switch_and_deletions_are_committed(
    client: TestClient, build_org: Org, session: Session
) -> None:
    """A change must survive the end of the request: work the request did not commit is rolled
    back (here: by rolling the test session back, as closing a real request session does)."""
    org = build_org
    entry = _entry(session, org.id, "k")
    session.commit()

    client.put(_u(org, "/settings"), json={"memory_enabled": True}, headers=org.headers["admin"])
    assert client.delete(_u(org, f"/{entry}"), headers=org.headers["admin"]).status_code == 204
    session.rollback()

    assert (
        client.get(_u(org, "/settings"), headers=org.headers["viewer"]).json()["memory_enabled"]
        is True
    )
    assert _keys(client, org, "admin") == []
