"""Seam 1: OAuth flow security: state validation, CSRF protection, PKCE, callback endpoint."""

from urllib.parse import parse_qs, urlparse

from db_support import Builder, FakeClock
from fake_google import FakeGoogle
from fastapi.testclient import TestClient
from integration_helpers import Org, callback, make_org, start_connect
from sqlalchemy import text
from sqlalchemy.orm import Session

from agentflow_integrations import code_challenge


def test_start_connect_returns_a_google_url_with_state_pkce_and_minimum_scope(
    client: TestClient, build_org: Org
) -> None:
    url, state = start_connect(client, build_org)

    query = {k: v[0] for k, v in parse_qs(urlparse(url).query).items()}
    assert urlparse(url).netloc == "accounts.google.com"
    assert query["code_challenge_method"] == "S256"
    assert query["scope"] == "https://www.googleapis.com/auth/gmail.readonly"
    assert query["state"] == state
    assert "client_secret" not in query and "test-client-secret" not in url


def test_completing_the_flow_uses_the_pkce_verifier_and_creates_an_active_connection(
    client: TestClient, build_org: Org, google: FakeGoogle
) -> None:
    url, state = start_connect(client, build_org)

    response = callback(client, state)

    assert response.status_code == 200
    body = response.json()
    assert (body["provider"], body["external_account_id"], body["status"]) == (
        "gmail",
        "me@example.com",
        "active",
    )
    verifier = google.requests[0].form["code_verifier"]
    assert code_challenge(verifier) == parse_qs(urlparse(url).query)["code_challenge"][0]


def test_state_and_verifier_are_not_stored_in_plaintext(
    client: TestClient, build_org: Org, session: Session
) -> None:
    _, state = start_connect(client, build_org)

    stored = session.execute(
        text("select state_hash, encrypted_code_verifier from oauth_states")
    ).one()

    assert state not in stored.state_hash
    assert len(stored.state_hash) == 64
    assert isinstance(stored.encrypted_code_verifier, bytes | memoryview)


def test_a_state_can_only_be_used_once(client: TestClient, build_org: Org) -> None:
    _, state = start_connect(client, build_org)

    first = callback(client, state)
    replay = callback(client, state)

    assert first.status_code == 200
    assert replay.status_code == 400


def test_an_expired_state_is_rejected(
    client: TestClient, build_org: Org, clock: FakeClock, session: Session
) -> None:
    _, state = start_connect(client, build_org)
    clock.advance(minutes=11)

    response = callback(client, state)

    assert response.status_code == 400
    assert session.execute(text("select count(*) from integration_connections")).scalar_one() == 0


def test_an_unknown_or_forged_state_is_rejected(client: TestClient, google: FakeGoogle) -> None:
    response = callback(client, "forged-state-value")

    assert response.status_code == 400
    assert google.requests == []  # never reaches Google


def test_a_state_started_by_another_user_is_rejected_for_an_authenticated_browser(
    client: TestClient, build_org: Org
) -> None:
    _, state = start_connect(client, build_org, role="admin")

    attacker = client.get(
        "/integrations/gmail/callback",
        params={"state": state, "code": "good-code"},
        headers=build_org.headers["viewer"],
    )
    legit = client.get(
        "/integrations/gmail/callback",
        params={"state": state, "code": "good-code"},
        headers=build_org.headers["admin"],
    )

    assert attacker.status_code == 400
    assert legit.status_code == 200  # a rejected attempt does not burn the real user's state


def test_the_connection_lands_in_the_organization_that_started_the_flow(
    client: TestClient, build_org: Org, build: Builder, session: Session
) -> None:
    other = make_org(client, build, "other")
    _, state = start_connect(client, build_org)

    callback(client, state)

    rows = session.execute(text("select organization_id from integration_connections")).all()
    assert [r.organization_id for r in rows] == [build_org.id]
    assert other.id != build_org.id


def test_a_provider_error_or_bad_code_is_a_safe_400_and_burns_the_state(
    client: TestClient, build_org: Org, session: Session
) -> None:
    _, denied_state = start_connect(client, build_org)
    _, bad_code_state = start_connect(client, build_org)

    denied = client.get(
        "/integrations/gmail/callback",
        params={"state": denied_state, "error": "access_denied"},
    )
    bad = callback(client, bad_code_state, code="wrong")
    retry = callback(client, bad_code_state)

    assert denied.status_code == 400
    assert bad.status_code == 400
    assert "wrong" not in bad.text
    assert retry.status_code == 400
    assert session.execute(text("select count(*) from integration_connections")).scalar_one() == 0
