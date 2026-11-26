"""Review fixes for ADR-013: callback headers, browser binding of the OAuth state, grant
validation and quota-exempt re-authorization."""

import uuid
from urllib.parse import parse_qs, urlparse

import pytest
from billing_helpers import BillingOrg
from db_support import Builder, FakeClock
from fake_google import FakeGoogle
from fastapi.testclient import TestClient
from integration_helpers import Org, callback, connect, start_connect
from sqlalchemy.orm import Session
from test_integration_credentials import service

from app.core.config import Settings
from app.services.errors import PermissionDeniedError

CALLBACK_PATH = "/integrations/gmail/callback"


def test_callback_responses_are_never_cached_or_leaked_by_referrer(
    client: TestClient, build_org: Org
) -> None:
    _, state = start_connect(client, build_org)

    ok = callback(client, state)
    rejected = callback(client, "unknown-state")

    for response in (ok, rejected):
        assert response.headers["cache-control"] == "no-store"
        assert response.headers["referrer-policy"] == "no-referrer"
    assert (ok.status_code, rejected.status_code) == (200, 400)


def test_start_connect_response_is_not_cacheable(client: TestClient, build_org: Org) -> None:
    response = client.post(build_org.url("/gmail/connect"), headers=build_org.headers["admin"])

    assert response.headers["cache-control"] == "no-store"


def test_start_connect_binds_the_flow_to_the_browser_with_a_scoped_httponly_cookie(
    client: TestClient, build_org: Org
) -> None:
    response = client.post(build_org.url("/gmail/connect"), headers=build_org.headers["admin"])

    cookies = response.headers.get_list("set-cookie")
    assert len(cookies) == 1
    cookie = cookies[0].lower()
    assert "httponly" in cookie
    assert "samesite=lax" in cookie
    assert f"path={CALLBACK_PATH}" in cookie
    assert "max-age=600" in cookie


def test_a_callback_from_a_browser_that_did_not_start_the_flow_is_rejected(
    client: TestClient, build_org: Org, google: FakeGoogle
) -> None:
    _, state = start_connect(client, build_org)
    client.cookies.clear()  # the victim's browser never called start-connect

    response = callback(client, state)

    assert response.status_code == 400
    assert response.json() == {"detail": "invalid or expired authorization"}
    assert google.requests == []


def test_a_callback_with_a_wrong_binding_cookie_is_rejected_and_keeps_the_state_usable(
    client: TestClient, build_org: Org
) -> None:
    _, state = start_connect(client, build_org)
    genuine = dict(client.cookies)
    client.cookies.clear()
    client.cookies.set(next(iter(genuine)), "forged", path=CALLBACK_PATH)

    forged = callback(client, state)
    client.cookies.clear()
    for name, value in genuine.items():
        client.cookies.set(name, value, path=CALLBACK_PATH)
    genuine_browser = callback(client, state)

    assert forged.status_code == 400
    assert genuine_browser.status_code == 200


def test_the_original_browser_completes_the_flow_and_the_cookie_is_cleared(
    client: TestClient, build_org: Org
) -> None:
    _, state = start_connect(client, build_org)

    response = callback(client, state)

    assert response.status_code == 200
    assert "max-age=0" in response.headers["set-cookie"].lower()


def test_two_flows_in_two_tabs_do_not_clobber_each_other(
    client: TestClient, build_org: Org
) -> None:
    _, first = start_connect(client, build_org)
    _, second = start_connect(client, build_org)

    assert callback(client, first).status_code == 200
    assert callback(client, second).status_code == 200


def test_an_api_client_with_a_bearer_token_needs_no_cookie(
    client: TestClient, build_org: Org
) -> None:
    _, state = start_connect(client, build_org)
    client.cookies.clear()

    response = client.get(
        CALLBACK_PATH,
        params={"state": state, "code": "good-code"},
        headers=build_org.headers["admin"],
    )

    assert response.status_code == 200


def test_a_grant_without_gmail_access_is_a_typed_error_and_creates_no_connection(
    client: TestClient, build_org: Org, google: FakeGoogle
) -> None:
    google.granted_scope = "openid https://www.googleapis.com/auth/userinfo.email"
    _, state = start_connect(client, build_org)

    response = callback(client, state)

    assert response.status_code == 400
    assert response.json()["code"] == "insufficient_scope"
    listed = client.get(build_org.url(), headers=build_org.headers["admin"]).json()
    assert listed == []


def test_a_grant_without_a_refresh_token_is_a_typed_error_and_creates_no_connection(
    client: TestClient, build_org: Org, google: FakeGoogle
) -> None:
    google.omit_refresh_token = True
    _, state = start_connect(client, build_org)

    response = callback(client, state)

    assert response.status_code == 400
    assert response.json()["code"] == "missing_refresh_token"
    assert client.get(build_org.url(), headers=build_org.headers["admin"]).json() == []


def at_the_limit(client: TestClient, build: Builder, acme: BillingOrg) -> str:
    """One real connection plus one more fills the free plan (2); returns the real one's id."""
    real = client.post(acme.url("/integrations/gmail/connect"), headers=acme.headers["admin"])
    state = parse_qs(urlparse(real.json()["authorization_url"]).query)["state"][0]
    connection_id = str(callback(client, state).json()["id"])
    build.connection(acme.id, build.user(), account="filler@example.com", status="active")
    return connection_id


def test_reauthorizing_an_existing_connection_is_not_blocked_by_the_plan_limit(
    client: TestClient, build: Builder, acme: BillingOrg
) -> None:
    connection_id = at_the_limit(client, build, acme)
    url = acme.url("/integrations/gmail/connect")

    new_account = client.post(url, headers=acme.headers["admin"])
    reauthorize = client.post(
        url, params={"reauthorize": connection_id}, headers=acme.headers["admin"]
    )
    state = parse_qs(urlparse(reauthorize.json()["authorization_url"]).query)["state"][0]
    completed = callback(client, state)

    assert new_account.status_code == 402
    assert reauthorize.status_code == 200
    assert completed.status_code == 200
    assert completed.json()["id"] == connection_id


def test_reauthorize_must_name_a_live_connection_of_this_organization(
    client: TestClient, build: Builder, acme: BillingOrg
) -> None:
    connection_id = at_the_limit(client, build, acme)
    url = acme.url("/integrations/gmail/connect")
    admin = acme.headers["admin"]
    client.delete(acme.url(f"/integrations/{connection_id}"), headers=admin)  # now revoked
    build.connection(acme.id, build.user(), account="filler2@example.com", status="active")

    revoked = client.post(url, params={"reauthorize": connection_id}, headers=admin)
    unknown = client.post(url, params={"reauthorize": str(uuid.uuid4())}, headers=admin)

    assert revoked.status_code == 402  # a revoked account would need a new slot
    assert unknown.status_code == 404


@pytest.mark.parametrize(
    ("role", "allowed"),
    [("owner", True), ("admin", True), ("editor", False), ("viewer", False)],
)
def test_only_admins_and_owners_may_read_mail_content(
    client: TestClient,
    build_org: Org,
    session: Session,
    clock: FakeClock,
    google: FakeGoogle,
    api_settings: Settings,
    role: str,
    allowed: bool,
) -> None:
    google.add_message("m1")
    created = connect(client, build_org)
    svc = service(session, build_org, clock, google, api_settings, role=role)
    connection_id = uuid.UUID(created["id"])

    if allowed:
        assert [m.message_id for m in svc.list_unread(connection_id, limit=5)] == ["m1"]
        assert svc.read_message(connection_id, "m1").metadata.message_id == "m1"
    else:
        with pytest.raises(PermissionDeniedError):
            svc.list_unread(connection_id, limit=5)
        with pytest.raises(PermissionDeniedError):
            svc.read_message(connection_id, "m1")
        assert not [r for r in google.requests if "/messages" in r.url]


def test_every_role_can_still_see_that_a_connection_exists(
    client: TestClient, build_org: Org
) -> None:
    created = connect(client, build_org)

    for role in ("viewer", "editor"):
        response = client.get(build_org.url(f"/{created['id']}"), headers=build_org.headers[role])
        assert response.status_code == 200
