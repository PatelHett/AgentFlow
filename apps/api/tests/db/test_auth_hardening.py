"""Review fixes for ADR-004: provider built only for login, refresh-token reuse, token headers."""

import pytest
from auth_helpers import bearer, login
from db_support import FakeClock
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.api.dependencies import get_settings
from app.core.config import Settings


def test_authenticated_routes_do_not_need_the_login_provider(
    client: TestClient, api_settings: Settings
) -> None:
    tokens = login(client)
    # A server whose configuration does not allow the dev provider (only login needs a provider).
    production = api_settings.model_copy(update={"environment": "production"})
    client.app.dependency_overrides[get_settings] = lambda: production  # type: ignore[attr-defined]

    me = client.get("/auth/me", headers=bearer(tokens))
    login_attempt = client.post("/auth/login", json={"credential": "dev:eve@example.com"})

    assert me.status_code == 200
    assert login_attempt.status_code == 503
    assert login_attempt.json() == {"detail": "authentication is not available"}


def revoked(session: Session) -> int:
    return int(
        session.execute(
            text("select count(*) from auth_sessions where revoked_at is not null")
        ).scalar_one()
    )


def audit_actions(session: Session) -> list[str]:
    return list(
        session.execute(text("select action from audit_logs order by created_at")).scalars()
    )


def test_reusing_a_rotated_refresh_token_revokes_the_whole_session(
    client: TestClient, session: Session
) -> None:
    first = login(client)
    client.post("/organizations", json={"name": "Acme", "slug": "acme"}, headers=bearer(first))
    second = client.post("/auth/refresh", json={"refresh_token": first["refresh_token"]}).json()

    replay = client.post("/auth/refresh", json={"refresh_token": first["refresh_token"]})

    assert replay.status_code == 401
    # The legitimate client (holding the newest token) must now re-authenticate.
    assert client.get("/auth/me", headers=bearer(second)).status_code == 401
    assert (
        client.post("/auth/refresh", json={"refresh_token": second["refresh_token"]}).status_code
        == 401
    )
    assert revoked(session) == 1
    assert "auth.refresh_token_reused" in audit_actions(session)


def test_an_unknown_refresh_token_revokes_nothing(client: TestClient, session: Session) -> None:
    tokens = login(client)

    bogus = client.post("/auth/refresh", json={"refresh_token": "x" * 43})

    assert bogus.status_code == 401
    assert client.get("/auth/me", headers=bearer(tokens)).status_code == 200
    assert revoked(session) == 0


def test_reuse_after_the_session_expired_is_just_rejected(
    client: TestClient, clock: FakeClock
) -> None:
    first = login(client)
    client.post("/auth/refresh", json={"refresh_token": first["refresh_token"]})
    clock.advance(days=31)

    replay = client.post("/auth/refresh", json={"refresh_token": first["refresh_token"]})

    assert replay.status_code == 401


@pytest.mark.parametrize("path", ["/auth/login", "/auth/refresh"])
def test_token_bearing_responses_are_never_cached_or_leaked_by_referrer(
    client: TestClient, path: str
) -> None:
    tokens = login(client)
    body = (
        {"credential": "dev:alice@example.com"}
        if path == "/auth/login"
        else {"refresh_token": tokens["refresh_token"]}
    )

    response = client.post(path, json=body)

    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["referrer-policy"] == "no-referrer"
