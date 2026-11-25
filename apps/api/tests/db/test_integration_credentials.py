"""Seam 2: credential protection: ciphertext only, no leaks, refresh, revocation, expiry."""

import datetime as dt
import logging

import pytest
from auth_helpers import login_headers
from db_support import FakeClock
from fake_google import FakeGoogle
from fastapi.testclient import TestClient
from integration_helpers import Org, connect, make_org
from pydantic import SecretStr
from sqlalchemy import text
from sqlalchemy.orm import Session

from agentflow_integrations import (
    ConnectorError,
    CredentialCipher,
    ErrorCode,
    SealedCredentials,
)
from app.api.dependencies import get_cipher, get_connectors
from app.core.config import Settings
from app.repositories.identity import IdentityRepository
from app.services.errors import ConnectionUnusableError
from app.services.integrations import ConnectionService

# The authorization code itself is not listed: it is single use and useless without the PKCE
# verifier, but the test client (like uvicorn) logs the callback URL that carries it.
SECRETS = ("access-1", "refresh-1", "test-client-secret")


def stored(session: Session, connection_id: str) -> tuple[bytes, str]:
    row = session.execute(
        text(
            "select encrypted_credentials, encryption_key_id from integration_connections "
            "where id = :i"
        ),
        {"i": connection_id},
    ).one()
    return bytes(row.encrypted_credentials), row.encryption_key_id


def status_of(session: Session, connection_id: str) -> str:
    return str(
        session.execute(
            text("select status from integration_connections where id = :i"),
            {"i": connection_id},
        ).scalar_one()
    )


def service(
    session: Session,
    org: Org,
    clock: FakeClock,
    google: FakeGoogle,
    settings: Settings,
    role: str = "admin",
) -> ConnectionService:
    scope = IdentityRepository(session).open_scope(org.user_ids[role], org.id)
    return ConnectionService(
        session,
        scope,
        clock,
        get_connectors(settings, google.client()),
        get_cipher(settings),
        dt.timedelta(minutes=10),
    )


def test_only_ciphertext_is_stored_and_it_decrypts_with_the_configured_key(
    client: TestClient, build_org: Org, session: Session, api_settings: Settings
) -> None:
    created = connect(client, build_org)

    ciphertext, key_id = stored(session, created["id"])

    assert ciphertext
    for secret in ("access-1", "refresh-1"):
        assert secret.encode() not in ciphertext
    assert key_id == "test-key"
    cipher = get_cipher(api_settings)
    assert cipher is not None
    tokens = cipher.unseal(SealedCredentials(ciphertext, key_id))
    assert (tokens.access_token, tokens.refresh_token) == ("access-1", "refresh-1")


def test_no_secret_appears_in_logs_or_responses_across_the_whole_lifecycle(
    client: TestClient,
    build_org: Org,
    session: Session,
    clock: FakeClock,
    google: FakeGoogle,
    api_settings: Settings,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG)
    google.add_message("m1")
    created = connect(client, build_org)
    svc = service(session, build_org, clock, google, api_settings)
    clock.advance(hours=2)
    svc.list_unread(uuid_of(created), limit=5)  # triggers a refresh
    responses = [
        client.get(build_org.url(), headers=build_org.headers["viewer"]).text,
        client.get(build_org.url(f"/{created['id']}"), headers=build_org.headers["viewer"]).text,
        str(created),
    ]
    google.gmail_status = 500  # Google's error echoes the bearer token in its body
    with pytest.raises(ConnectorError) as raised:
        svc.list_unread(uuid_of(created), limit=5)
    client.delete(build_org.url(f"/{created['id']}"), headers=build_org.headers["admin"])

    everything = caplog.text + "".join(responses) + str(raised.value)
    for secret in (*SECRETS, "access-2"):
        assert secret not in everything


def uuid_of(created: dict[str, str]):  # type: ignore[no-untyped-def]
    import uuid

    return uuid.UUID(created["id"])


def test_a_fresh_token_is_used_without_refreshing(
    client: TestClient,
    build_org: Org,
    session: Session,
    clock: FakeClock,
    google: FakeGoogle,
    api_settings: Settings,
) -> None:
    google.add_message("m1")
    created = connect(client, build_org)

    service(session, build_org, clock, google, api_settings).list_unread(uuid_of(created), limit=5)

    assert google.refresh_count == 0


def test_an_expired_access_token_is_refreshed_and_the_new_one_stored_encrypted(
    client: TestClient,
    build_org: Org,
    session: Session,
    clock: FakeClock,
    google: FakeGoogle,
    api_settings: Settings,
) -> None:
    google.add_message("m1")
    created = connect(client, build_org)
    clock.advance(hours=2)

    listed = service(session, build_org, clock, google, api_settings).list_unread(
        uuid_of(created), limit=5
    )

    assert [m.message_id for m in listed] == ["m1"]
    assert google.refresh_count == 1
    assert google.requests[-2].authorization == "Bearer access-2"
    ciphertext, key_id = stored(session, created["id"])
    assert b"access-2" not in ciphertext
    cipher = get_cipher(api_settings)
    assert cipher is not None
    assert cipher.unseal(SealedCredentials(ciphertext, key_id)).access_token == "access-2"
    assert status_of(session, created["id"]) == "active"


def test_a_rejected_refresh_marks_the_connection_expired_and_requires_reconnecting(
    client: TestClient,
    build_org: Org,
    session: Session,
    clock: FakeClock,
    google: FakeGoogle,
    api_settings: Settings,
) -> None:
    created = connect(client, build_org)
    clock.advance(hours=2)
    google.valid_refresh_token = "revoked-by-user-in-google-account"
    svc = service(session, build_org, clock, google, api_settings)

    with pytest.raises(ConnectionUnusableError):
        svc.list_unread(uuid_of(created), limit=5)

    assert status_of(session, created["id"]) == "expired"
    fresh_login = login_headers(client, "viewer-a@example.com")  # the old access token expired too
    shown = client.get(build_org.url(f"/{created['id']}"), headers=fresh_login)
    assert shown.json()["status"] == "expired"
    calls_before = len(google.requests)
    with pytest.raises(ConnectionUnusableError):
        svc.list_unread(uuid_of(created), limit=5)
    assert len(google.requests) == calls_before  # an expired connection never calls Google


def test_a_token_google_rejects_before_its_expiry_also_marks_the_connection_expired(
    client: TestClient,
    build_org: Org,
    session: Session,
    clock: FakeClock,
    google: FakeGoogle,
    api_settings: Settings,
) -> None:
    created = connect(client, build_org)
    google.valid_access_tokens.clear()

    with pytest.raises(ConnectionUnusableError):
        service(session, build_org, clock, google, api_settings).list_unread(
            uuid_of(created), limit=5
        )

    assert status_of(session, created["id"]) == "expired"


def test_permission_denial_is_a_normalized_error_and_keeps_the_connection_active(
    client: TestClient,
    build_org: Org,
    session: Session,
    clock: FakeClock,
    google: FakeGoogle,
    api_settings: Settings,
) -> None:
    created = connect(client, build_org)
    google.gmail_status = 403

    with pytest.raises(ConnectorError) as raised:
        service(session, build_org, clock, google, api_settings).list_unread(
            uuid_of(created), limit=5
        )

    assert raised.value.code is ErrorCode.PERMISSION_DENIED
    assert status_of(session, created["id"]) == "active"


def test_message_content_is_retrievable_through_the_service(
    client: TestClient,
    build_org: Org,
    session: Session,
    clock: FakeClock,
    google: FakeGoogle,
    api_settings: Settings,
) -> None:
    google.add_message("m1", text="body text")
    created = connect(client, build_org)

    message = service(session, build_org, clock, google, api_settings).read_message(
        uuid_of(created), "m1"
    )

    assert message.body_text == "body text"
    assert message.content_trust == "untrusted"


def test_status_check_reports_active_expired_and_error(
    client: TestClient, build_org: Org, google: FakeGoogle
) -> None:
    created = connect(client, build_org)
    url, headers = build_org.url(f"/{created['id']}/check"), build_org.headers["admin"]

    healthy = client.post(url, headers=headers)
    google.gmail_status = 403
    denied = client.post(url, headers=headers)
    google.gmail_status = None
    google.valid_access_tokens.clear()
    expired = client.post(url, headers=headers)
    after_expiry = client.post(url, headers=headers)

    assert healthy.json()["status"] == "active"
    assert healthy.json()["last_checked_at"] is not None
    assert denied.json()["status"] == "error"
    assert expired.json()["status"] == "expired"
    assert after_expiry.json()["status"] == "expired"  # an expired connection stays expired


def test_status_check_needs_the_manage_permission(client: TestClient, build_org: Org) -> None:
    created = connect(client, build_org)

    response = client.post(
        build_org.url(f"/{created['id']}/check"), headers=build_org.headers["viewer"]
    )

    assert response.status_code == 403


def test_disconnect_revokes_the_refresh_token_and_wipes_the_stored_credentials(
    client: TestClient, build_org: Org, session: Session, google: FakeGoogle
) -> None:
    created = connect(client, build_org)

    client.delete(build_org.url(f"/{created['id']}"), headers=build_org.headers["admin"])

    assert google.requests[-1].form == {"token": "refresh-1"}
    assert stored(session, created["id"])[0] == b""
    assert status_of(session, created["id"]) == "revoked"


def test_disconnect_still_succeeds_locally_when_google_is_unreachable(
    client: TestClient, build_org: Org, session: Session, google: FakeGoogle
) -> None:
    created = connect(client, build_org)
    google.revoke_status = 503

    response = client.delete(build_org.url(f"/{created['id']}"), headers=build_org.headers["admin"])

    assert response.status_code == 204
    assert status_of(session, created["id"]) == "revoked"


def test_a_revoked_connection_cannot_be_used(
    client: TestClient,
    build_org: Org,
    session: Session,
    clock: FakeClock,
    google: FakeGoogle,
    api_settings: Settings,
) -> None:
    created = connect(client, build_org)
    client.delete(build_org.url(f"/{created['id']}"), headers=build_org.headers["admin"])

    with pytest.raises(ConnectionUnusableError):
        service(session, build_org, clock, google, api_settings).list_unread(
            uuid_of(created), limit=1
        )


def test_credentials_sealed_with_an_old_key_survive_rotation_and_are_resealed(
    client: TestClient,
    build_org: Org,
    session: Session,
    clock: FakeClock,
    google: FakeGoogle,
    api_settings: Settings,
) -> None:
    google.add_message("m1")
    created = connect(client, build_org)
    old = api_settings.encryption_keys
    assert old is not None
    from cryptography.fernet import Fernet

    rotated = api_settings.model_copy(
        update={
            "encryption_keys": SecretStr(
                f"new-key:{Fernet.generate_key().decode()},{old.get_secret_value()}"
            )
        }
    )
    clock.advance(hours=2)

    service(session, build_org, clock, google, rotated).list_unread(uuid_of(created), limit=1)

    ciphertext, key_id = stored(session, created["id"])
    assert key_id == "new-key"
    cipher = get_cipher(rotated)
    assert isinstance(cipher, CredentialCipher)
    assert cipher.unseal(SealedCredentials(ciphertext, key_id)).access_token == "access-2"


def test_a_second_organization_cannot_use_a_foreign_connection_through_the_service(
    client: TestClient,
    build_org: Org,
    session: Session,
    clock: FakeClock,
    google: FakeGoogle,
    api_settings: Settings,
    build: object,
) -> None:
    from db_support import Builder

    assert isinstance(build, Builder)
    other = make_org(client, build, "other")
    created = connect(client, other)

    from app.services.errors import NotFoundError

    with pytest.raises(NotFoundError):
        service(session, build_org, clock, google, api_settings).list_unread(
            uuid_of(created), limit=1
        )
