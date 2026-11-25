"""Seam 4: connection API: connect/status/disconnect, org-scoped, role-checked, isolated."""

import uuid

import pytest
from db_support import Builder
from fake_google import FakeGoogle
from fastapi.testclient import TestClient
from integration_helpers import Org, connect, make_org

from app.core.config import Settings


def test_connected_account_is_listed_with_status_and_no_credentials(
    client: TestClient, build_org: Org
) -> None:
    created = connect(client, build_org)

    listed = client.get(build_org.url(), headers=build_org.headers["viewer"])
    detail = client.get(build_org.url(f"/{created['id']}"), headers=build_org.headers["viewer"])

    assert listed.status_code == 200
    assert [c["id"] for c in listed.json()] == [created["id"]]
    assert detail.json()["status"] == "active"
    for body in (listed.text, detail.text):
        for secret in ("access-1", "refresh-1", "encrypted", "key_id", "test-key"):
            assert secret not in body


@pytest.mark.parametrize(
    ("role", "may_manage"),
    [("owner", True), ("admin", True), ("editor", False), ("viewer", False)],
)
def test_only_admins_and_owners_may_connect_and_disconnect(
    client: TestClient, build_org: Org, role: str, may_manage: bool
) -> None:
    created = connect(client, build_org)

    connect_response = client.post(build_org.url("/gmail/connect"), headers=build_org.headers[role])
    disconnect = client.delete(build_org.url(f"/{created['id']}"), headers=build_org.headers[role])

    assert (connect_response.status_code == 200) is may_manage
    assert (disconnect.status_code == 204) is may_manage
    if not may_manage:
        assert connect_response.status_code == disconnect.status_code == 403


def test_every_member_role_can_list_connections(client: TestClient, build_org: Org) -> None:
    for role in ("owner", "admin", "editor", "viewer"):
        assert client.get(build_org.url(), headers=build_org.headers[role]).status_code == 200


def test_disconnect_revokes_at_the_provider_and_marks_the_connection_revoked(
    client: TestClient, build_org: Org, google: FakeGoogle
) -> None:
    created = connect(client, build_org)

    response = client.delete(build_org.url(f"/{created['id']}"), headers=build_org.headers["admin"])
    after = client.get(build_org.url(f"/{created['id']}"), headers=build_org.headers["viewer"])

    assert response.status_code == 204
    assert google.requests[-1].url.endswith("/revoke")
    assert after.json()["status"] == "revoked"


def test_reconnecting_the_same_account_reuses_the_connection(
    client: TestClient, build_org: Org
) -> None:
    first = connect(client, build_org)
    client.delete(build_org.url(f"/{first['id']}"), headers=build_org.headers["admin"])
    second = connect(client, build_org)

    listed = client.get(build_org.url(), headers=build_org.headers["viewer"]).json()

    assert second["id"] == first["id"]
    assert [(c["id"], c["status"]) for c in listed] == [(first["id"], "active")]


def test_another_organizations_connection_is_invisible_and_untouchable(
    client: TestClient, build_org: Org, build: Builder
) -> None:
    other = make_org(client, build, "other")
    mine = connect(client, build_org)
    theirs = connect(client, other)

    own_list = client.get(build_org.url(), headers=build_org.headers["owner"]).json()
    cross_get = client.get(build_org.url(f"/{theirs['id']}"), headers=build_org.headers["owner"])
    cross_delete = client.delete(
        build_org.url(f"/{theirs['id']}"), headers=build_org.headers["owner"]
    )
    still_there = client.get(other.url(f"/{theirs['id']}"), headers=other.headers["owner"])

    assert [c["id"] for c in own_list] == [mine["id"]]
    assert cross_get.status_code == 404
    assert cross_delete.status_code == 404
    assert still_there.json()["status"] == "active"


def test_a_non_member_cannot_see_the_organizations_integrations(
    client: TestClient, build_org: Org, build: Builder
) -> None:
    other = make_org(client, build, "other")

    list_response = client.get(build_org.url(), headers=other.headers["owner"])
    connect_response = client.post(build_org.url("/gmail/connect"), headers=other.headers["owner"])

    assert list_response.status_code == 404
    assert connect_response.status_code == 404


def test_a_member_of_two_organizations_cannot_reach_one_through_the_other(
    client: TestClient, build_org: Org, build: Builder
) -> None:
    other = make_org(client, build, "other")
    build.member(other.id, build_org.user_ids["owner"], "owner")
    theirs = connect(client, other)

    via_wrong_org = client.get(
        build_org.url(f"/{theirs['id']}"), headers=build_org.headers["owner"]
    )

    assert via_wrong_org.status_code == 404


def test_integration_routes_require_authentication(client: TestClient, build_org: Org) -> None:
    assert client.get(build_org.url()).status_code == 401
    assert client.post(build_org.url("/gmail/connect")).status_code == 401
    assert client.delete(build_org.url(f"/{uuid.uuid4()}")).status_code == 401


def test_an_unknown_connection_or_provider_is_404(client: TestClient, build_org: Org) -> None:
    headers = build_org.headers["admin"]

    assert client.get(build_org.url(f"/{uuid.uuid4()}"), headers=headers).status_code == 404
    assert client.delete(build_org.url(f"/{uuid.uuid4()}"), headers=headers).status_code == 404
    assert client.post(build_org.url("/slack/connect"), headers=headers).status_code == 404


def test_connecting_without_google_credentials_is_a_clear_503(
    client: TestClient, build_org: Org, api_settings: Settings
) -> None:
    api_settings.google_client_id = ""

    response = client.post(build_org.url("/gmail/connect"), headers=build_org.headers["admin"])

    assert response.status_code == 503
