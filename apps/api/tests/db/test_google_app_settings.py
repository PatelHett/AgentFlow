"""ADR-033: the organization's Google app. Owner/Admin configure it once; the secret is
write-only; every member sees only whether people can connect."""

import logging
from typing import Any

import pytest
from db_support import Builder
from fastapi.testclient import TestClient
from integration_helpers import Org, make_org
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.config import Settings

SECRET = "GOCSPX-never-shown-again-123"
BODY = {
    "client_id": "acme.apps.googleusercontent.com",
    "client_secret": SECRET,
    "public_base_url": "https://flow.acme.com",
}


def url(org: Org) -> str:
    return org.url("/google-app")


def save(client: TestClient, org: Org, role: str = "admin", **overrides: Any) -> Any:  # noqa: ANN401
    return client.put(url(org), headers=org.headers[role], json={**BODY, **overrides})


@pytest.fixture
def no_env_google(api_settings: Settings) -> Settings:
    api_settings.google_client_id = ""
    api_settings.google_client_secret = None
    return api_settings


def test_nothing_is_configured_until_an_admin_saves_it(
    client: TestClient, build_org: Org, no_env_google: Settings
) -> None:
    status = client.get(url(build_org), headers=build_org.headers["editor"]).json()

    assert status["configured"] is False
    assert status["source"] == "none"
    assert status["can_manage"] is False


@pytest.mark.parametrize(
    ("role", "allowed"),
    [("owner", True), ("admin", True), ("editor", False), ("viewer", False)],
)
def test_only_owners_and_admins_configure_the_google_app(
    client: TestClient, build_org: Org, no_env_google: Settings, role: str, allowed: bool
) -> None:
    response = save(client, build_org, role)

    assert response.status_code == (200 if allowed else 403)
    removed = client.delete(url(build_org), headers=build_org.headers[role])
    assert removed.status_code == (204 if allowed else 403)


def test_the_redirect_uri_is_derived_from_the_public_base_url(
    client: TestClient, build_org: Org, no_env_google: Settings
) -> None:
    saved = save(client, build_org, public_base_url="https://flow.acme.com/").json()

    assert saved["redirect_uri"] == "https://flow.acme.com/api/integrations/gmail/callback"
    assert saved["public_base_url"] == "https://flow.acme.com"
    assert saved["configured"] is True
    assert saved["source"] == "organization"


def test_members_see_only_whether_it_is_configured_never_the_setup_values(
    client: TestClient, build_org: Org, no_env_google: Settings
) -> None:
    save(client, build_org)

    editor = client.get(url(build_org), headers=build_org.headers["editor"]).json()
    admin = client.get(url(build_org), headers=build_org.headers["admin"]).json()

    assert editor["configured"] is True
    assert editor["client_id"] is None
    assert editor["redirect_uri"] is None
    assert admin["client_id"] == BODY["client_id"]
    assert admin["has_secret"] is True


def test_the_secret_is_write_only_encrypted_and_never_logged_or_audited(
    client: TestClient,
    build_org: Org,
    session: Session,
    no_env_google: Settings,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG)
    responses = [
        save(client, build_org).text,
        client.get(url(build_org), headers=build_org.headers["admin"]).text,
        client.get(url(build_org), headers=build_org.headers["viewer"]).text,
    ]
    stored = session.execute(
        text("select encrypted_client_secret, encryption_key_id from organization_google_apps")
    ).one()
    audit = session.execute(text("select details::text from audit_logs")).scalars().all()

    assert SECRET.encode() not in bytes(stored[0])
    assert stored[1] == "test-key"
    for blob in (*responses, caplog.text, *audit):
        assert SECRET not in blob
    assert "google_app.configured" in str(
        session.execute(text("select action from audit_logs")).scalars().all()
    )


def test_a_validation_error_does_not_echo_the_secret(
    client: TestClient, build_org: Org, no_env_google: Settings
) -> None:
    response = client.put(
        url(build_org),
        headers=build_org.headers["admin"],
        json={**BODY, "public_base_url": ""},
    )

    assert response.status_code == 422
    assert SECRET not in response.text


def test_the_secret_is_required_first_and_optional_when_updating(
    client: TestClient, build_org: Org, no_env_google: Settings, session: Session
) -> None:
    first = client.put(
        url(build_org),
        headers=build_org.headers["admin"],
        json={"client_id": "x", "public_base_url": "https://flow.acme.com"},
    )
    save(client, build_org)
    before = session.execute(
        text("select encrypted_client_secret from organization_google_apps")
    ).scalar_one()
    update = client.put(
        url(build_org),
        headers=build_org.headers["admin"],
        json={"client_id": "new-id", "public_base_url": "https://flow.acme.com"},
    )
    after = session.execute(
        text("select encrypted_client_secret, client_id from organization_google_apps")
    ).one()

    assert first.status_code == 422
    assert update.status_code == 200
    assert (bytes(after[0]), after[1]) == (bytes(before), "new-id")


@pytest.mark.parametrize(
    "bad",
    ["ftp://x.com", "http://flow.acme.com", "https://u:p@flow.acme.com", "https://x.com/a", "nope"],
)
def test_an_unsafe_public_base_url_is_refused(
    client: TestClient, build_org: Org, no_env_google: Settings, bad: str
) -> None:
    assert save(client, build_org, public_base_url=bad).status_code == 422


def test_plain_http_is_allowed_for_localhost_only(
    client: TestClient, build_org: Org, no_env_google: Settings
) -> None:
    assert save(client, build_org, public_base_url="http://localhost:3000").status_code == 200


def test_the_setting_is_per_organization(
    client: TestClient, build_org: Org, build: Builder, no_env_google: Settings
) -> None:
    other = make_org(client, build, "other")
    save(client, build_org)

    theirs = client.get(url(other), headers=other.headers["admin"]).json()

    assert theirs["configured"] is False
    assert client.get(url(build_org), headers=other.headers["admin"]).status_code == 404


def test_the_environment_stays_a_fallback(client: TestClient, build_org: Org) -> None:
    status = client.get(url(build_org), headers=build_org.headers["editor"]).json()

    assert (status["configured"], status["source"]) == (True, "environment")
