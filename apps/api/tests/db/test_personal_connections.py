"""ADR-033: a connection belongs to the person who connected it. Only they can use it; Admins and
Owners can see that it exists and revoke it, never use it."""

import uuid

import pytest
from auth_helpers import login_headers
from db_support import Builder, FakeClock
from fake_google import FakeGoogle
from fastapi.testclient import TestClient
from integration_helpers import Org, callback, connect, enroll, make_org
from personal_helpers import (
    authorization_query,
    enable_mailbox_tool,
    make_workflow,
    validate,
)
from sqlalchemy import text
from sqlalchemy.orm import Session
from test_integration_credentials import service

from app.core.config import Settings
from app.services.errors import NotFoundError, PermissionDeniedError


@pytest.fixture
def second_editor(client: TestClient, build: Builder, build_org: Org) -> dict[str, str]:
    enroll(client, build, build_org.id, "editor-b@example.com", "editor")
    return login_headers(client, "editor-b@example.com")


def issues(report: dict[str, object]) -> list[str]:
    raw = report["issues"]
    assert isinstance(raw, list)
    return [i["code"] for i in raw]


def test_two_people_can_connect_the_same_mailbox_as_separate_connections(
    client: TestClient, build_org: Org, second_editor: dict[str, str]
) -> None:
    first = connect(client, build_org, "editor")
    _, state = start_connect_as(client, build_org, second_editor)
    second = callback(client, state).json()

    assert second["id"] != first["id"]
    assert second["external_account_id"] == first["external_account_id"]


def start_connect_as(client: TestClient, org: Org, headers: dict[str, str]) -> tuple[str, str]:
    response = client.post(org.url("/gmail/connect"), headers=headers)
    assert response.status_code == 200, response.text
    url: str = response.json()["authorization_url"]
    return url, authorization_query(url)["state"]


def test_a_member_lists_only_their_own_connections(
    client: TestClient, build_org: Org, second_editor: dict[str, str]
) -> None:
    mine = connect(client, build_org, "editor")
    _, state = start_connect_as(client, build_org, second_editor)
    theirs = callback(client, state).json()

    own = client.get(build_org.url(), headers=build_org.headers["editor"]).json()
    peer = client.get(build_org.url(), headers=second_editor).json()
    viewer = client.get(build_org.url(), headers=build_org.headers["viewer"]).json()

    assert [c["id"] for c in own] == [mine["id"]]
    assert [c["id"] for c in peer] == [theirs["id"]]
    assert viewer == []
    assert all(c["mine"] for c in own + peer)
    assert all(c["owner_email"] is None for c in own)  # an owner's email is for Admins only


def test_admins_and_owners_see_everyones_connections_with_the_owner(
    client: TestClient, build_org: Org, second_editor: dict[str, str]
) -> None:
    mine = connect(client, build_org, "editor")
    _, state = start_connect_as(client, build_org, second_editor)
    theirs = callback(client, state).json()

    for role in ("admin", "owner"):
        everything = client.get(build_org.url(), headers=build_org.headers[role]).json()
        assert {c["id"] for c in everything} == {mine["id"], theirs["id"]}
        assert {c["owner_email"] for c in everything} == {
            "editor-a@example.com",
            "editor-b@example.com",
        }
        assert not any(c["mine"] for c in everything)
    only_mine = client.get(
        build_org.url(), headers=build_org.headers["admin"], params={"mine": "true"}
    ).json()
    assert only_mine == []


def test_nobody_else_can_use_a_connection_not_even_an_admin(
    client: TestClient,
    build_org: Org,
    session: Session,
    clock: FakeClock,
    google: FakeGoogle,
    api_settings: Settings,
) -> None:
    google.add_message("m1")
    created = connect(client, build_org, "editor")
    connection_id = uuid.UUID(created["id"])
    google.requests.clear()

    for role in ("admin", "owner"):
        svc = service(session, build_org, clock, google, api_settings, role=role)
        with pytest.raises(PermissionDeniedError):
            svc.list_unread(connection_id, limit=5)
        with pytest.raises(PermissionDeniedError):
            svc.read_message(connection_id, "m1")
        probe = client.post(
            build_org.url(f"/{created['id']}/check"), headers=build_org.headers[role]
        )
        assert probe.status_code == 403
    stranger = service(session, build_org, clock, google, api_settings, role="viewer")
    with pytest.raises((PermissionDeniedError, NotFoundError)):
        stranger.list_unread(connection_id, limit=5)
    assert not [r for r in google.requests if "gmail.googleapis.com" in r.url]


def test_only_the_owner_can_reauthorize_a_connection(
    client: TestClient, build_org: Org, second_editor: dict[str, str]
) -> None:
    created = connect(client, build_org, "editor")

    by_peer = client.post(
        build_org.url("/gmail/connect"),
        params={"reauthorize": created["id"]},
        headers=second_editor,
    )
    by_owner = client.post(
        build_org.url("/gmail/connect"),
        params={"reauthorize": created["id"]},
        headers=build_org.headers["editor"],
    )

    assert by_peer.status_code == 404
    assert by_owner.status_code == 200


def test_an_admin_revoking_someone_elses_connection_is_audited_and_wipes_the_credentials(
    client: TestClient, build_org: Org, session: Session
) -> None:
    created = connect(client, build_org, "editor")

    response = client.delete(build_org.url(f"/{created['id']}"), headers=build_org.headers["admin"])

    row = session.execute(
        text("select status, encrypted_credentials from integration_connections where id = :i"),
        {"i": created["id"]},
    ).one()
    audit = session.execute(
        text("select details from audit_logs where action = 'integration.disconnected'")
    ).scalar_one()
    assert response.status_code == 204
    assert (row[0], bytes(row[1])) == ("revoked", b"")
    assert audit["revoked_by_admin"] is True
    assert audit["owner_id"] == str(build_org.user_ids["editor"])


def test_another_organizations_admin_cannot_see_or_revoke_it(
    client: TestClient, build_org: Org, build: Builder
) -> None:
    other = make_org(client, build, "other")
    created = connect(client, build_org, "editor")

    assert (
        client.get(build_org.url(f"/{created['id']}"), headers=other.headers["admin"]).status_code
        == 404
    )
    assert (
        client.delete(other.url(f"/{created['id']}"), headers=other.headers["admin"]).status_code
        == 404
    )


# --- validation: "can this person's workflow use the connection?" ------------------------------


def test_validation_reports_someone_elses_connection_as_unusable(
    client: TestClient, build_org: Org, second_editor: dict[str, str]
) -> None:
    enable_mailbox_tool(client, build_org)
    workflow = make_workflow(client, build_org)
    mine = connect(client, build_org, "editor")
    _, state = start_connect_as(client, build_org, second_editor)
    theirs = callback(client, state).json()

    own = validate(client, build_org, workflow, mine["id"])
    foreign = validate(client, build_org, workflow, theirs["id"])
    admin_view = validate(client, build_org, workflow, mine["id"], role="admin")

    assert own["valid"] is True
    assert foreign["valid"] is False
    assert issues(foreign) == ["MISSING_CREDENTIALS"]
    assert issues(admin_view) == ["MISSING_CREDENTIALS"]  # an Admin cannot use it either


def test_validation_reports_a_revoked_connection_as_unusable(
    client: TestClient, build_org: Org
) -> None:
    enable_mailbox_tool(client, build_org)
    workflow = make_workflow(client, build_org)
    mine = connect(client, build_org, "editor")
    client.delete(build_org.url(f"/{mine['id']}"), headers=build_org.headers["editor"])

    assert issues(validate(client, build_org, workflow, mine["id"])) == ["MISSING_CREDENTIALS"]
