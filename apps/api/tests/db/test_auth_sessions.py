"""Seam 1: API authentication through the real app (login, refresh, expiry, logout)."""

from auth_helpers import bearer, login
from db_support import FakeClock
from fastapi.testclient import TestClient

PROTECTED = "/auth/me"


def test_unauthenticated_request_is_rejected_with_401(client: TestClient) -> None:
    response = client.get(PROTECTED)

    assert response.status_code == 401
    assert response.headers["www-authenticate"] == "Bearer"


def test_garbage_and_tampered_tokens_are_rejected(client: TestClient) -> None:
    token = login(client)["access_token"]
    tampered = token[:-3] + ("AAA" if token[-3:] != "AAA" else "BBB")

    garbage = client.get(PROTECTED, headers={"Authorization": "Bearer not-a-token"})
    forged = client.get(PROTECTED, headers={"Authorization": f"Bearer {tampered}"})

    assert garbage.status_code == 401
    assert forged.status_code == 401


def test_login_issues_tokens_that_identify_the_user(client: TestClient) -> None:
    tokens = login(client)

    me = client.get(PROTECTED, headers=bearer(tokens))

    assert me.status_code == 200
    assert me.json()["email"] == "alice@example.com"
    assert tokens["token_type"] == "bearer"  # noqa: S105


def test_login_with_a_bad_credential_is_rejected(client: TestClient) -> None:
    response = client.post("/auth/login", json={"credential": "not-valid"})

    assert response.status_code == 401


def test_access_token_expires_and_refresh_issues_a_new_one(
    client: TestClient, clock: FakeClock
) -> None:
    tokens = login(client)

    clock.advance(minutes=16)
    expired = client.get(PROTECTED, headers=bearer(tokens))
    refreshed = client.post("/auth/refresh", json={"refresh_token": tokens["refresh_token"]})

    assert expired.status_code == 401
    assert refreshed.status_code == 200
    assert client.get(PROTECTED, headers=bearer(refreshed.json())).status_code == 200


def test_refresh_tokens_rotate_so_a_used_one_is_rejected(client: TestClient) -> None:
    tokens = login(client)
    client.post("/auth/refresh", json={"refresh_token": tokens["refresh_token"]})

    replay = client.post("/auth/refresh", json={"refresh_token": tokens["refresh_token"]})

    assert replay.status_code == 401


def test_expired_session_cannot_be_refreshed_or_used(client: TestClient, clock: FakeClock) -> None:
    tokens = login(client)

    clock.advance(days=31)
    refresh = client.post("/auth/refresh", json={"refresh_token": tokens["refresh_token"]})
    access = client.get(PROTECTED, headers=bearer(tokens))

    assert refresh.status_code == 401
    assert access.status_code == 401


def test_logout_invalidates_the_session_immediately(client: TestClient) -> None:
    tokens = login(client)

    logout = client.post("/auth/logout", headers=bearer(tokens))
    access = client.get(PROTECTED, headers=bearer(tokens))
    refresh = client.post("/auth/refresh", json={"refresh_token": tokens["refresh_token"]})

    assert logout.status_code == 204
    assert access.status_code == 401
    assert refresh.status_code == 401


def test_logout_only_revokes_the_calling_session(client: TestClient) -> None:
    first = login(client)
    second = login(client)

    client.post("/auth/logout", headers=bearer(first))

    assert client.get(PROTECTED, headers=bearer(second)).status_code == 200
