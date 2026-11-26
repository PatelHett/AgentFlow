"""Encryption key rotation: re-sealing under the primary key and failing safely without a key."""

import pytest
from cryptography.fernet import Fernet
from db_support import FakeClock
from fake_google import FakeGoogle
from fastapi.testclient import TestClient
from integration_helpers import Org, connect
from pydantic import SecretStr
from sqlalchemy.orm import Session
from test_integration_credentials import service, stored, uuid_of

from app.api.dependencies import get_cipher, get_settings
from app.core.config import Settings
from app.services.credential_rotation import reencrypt_connections
from app.services.errors import ConnectionUnusableError


def rotated_settings(settings: Settings, *, keep_old: bool) -> Settings:
    old = settings.encryption_keys
    assert old is not None
    new = f"new-key:{Fernet.generate_key().decode()}"
    keys = f"{new},{old.get_secret_value()}" if keep_old else new
    return settings.model_copy(update={"encryption_keys": SecretStr(keys)})


def test_reencrypting_moves_every_connection_to_the_primary_key_so_the_old_key_can_go(
    client: TestClient,
    build_org: Org,
    session: Session,
    clock: FakeClock,
    google: FakeGoogle,
    api_settings: Settings,
) -> None:
    google.add_message("m1")
    created = connect(client, build_org)
    both = rotated_settings(api_settings, keep_old=True)
    cipher = get_cipher(both)
    assert cipher is not None

    report = reencrypt_connections(session, cipher)

    assert (report.resealed, report.failed) == (1, 0)
    assert stored(session, created["id"])[1] == "new-key"
    # Only the new key remains configured: the connection still works.
    only_new = both.model_copy(
        update={
            "encryption_keys": SecretStr(
                (both.encryption_keys or SecretStr("")).get_secret_value().split(",")[0]
            )
        }
    )
    listed = service(session, build_org, clock, google, only_new).list_unread(
        uuid_of(created), limit=1
    )
    assert [m.message_id for m in listed] == ["m1"]
    # A second run has nothing left to do.
    assert reencrypt_connections(session, cipher).resealed == 0


def test_reencrypting_skips_revoked_connections(
    client: TestClient, build_org: Org, session: Session, api_settings: Settings
) -> None:
    created = connect(client, build_org)
    client.delete(build_org.url(f"/{created['id']}"), headers=build_org.headers["admin"])
    cipher = get_cipher(rotated_settings(api_settings, keep_old=False))
    assert cipher is not None

    report = reencrypt_connections(session, cipher)

    assert (report.resealed, report.failed) == (0, 0)  # revoked rows hold no credentials


def test_reencrypting_reports_connections_whose_key_is_already_lost(
    client: TestClient, build_org: Org, session: Session, api_settings: Settings
) -> None:
    created = connect(client, build_org)
    cipher = get_cipher(rotated_settings(api_settings, keep_old=False))
    assert cipher is not None

    report = reencrypt_connections(session, cipher)

    assert (report.resealed, report.failed) == (0, 1)
    assert stored(session, created["id"])[1] == "test-key"  # untouched, still recoverable


def test_a_removed_key_gives_a_reconnect_error_not_a_500(
    client: TestClient,
    build_org: Org,
    api_settings: Settings,
) -> None:
    created = connect(client, build_org)
    lost = rotated_settings(api_settings, keep_old=False)
    client.app.dependency_overrides[get_settings] = lambda: lost  # type: ignore[attr-defined]

    response = client.post(
        build_org.url(f"/{created['id']}/check"), headers=build_org.headers["admin"]
    )

    assert response.status_code == 409
    assert response.json() == {
        "detail": "connection must be reconnected",
        "code": "reconnect_required",
    }


def test_mail_calls_with_a_removed_key_raise_the_reconnect_error(
    client: TestClient,
    build_org: Org,
    session: Session,
    clock: FakeClock,
    google: FakeGoogle,
    api_settings: Settings,
) -> None:
    created = connect(client, build_org)
    lost = rotated_settings(api_settings, keep_old=False)

    with pytest.raises(ConnectionUnusableError):
        service(session, build_org, clock, google, lost).list_unread(uuid_of(created), limit=1)


def test_a_malformed_encryption_key_setting_is_a_503_not_a_500(
    client: TestClient, build_org: Org, api_settings: Settings
) -> None:
    broken = api_settings.model_copy(update={"encryption_keys": SecretStr("not-a-key-pair")})
    client.app.dependency_overrides[get_settings] = lambda: broken  # type: ignore[attr-defined]

    response = client.post(build_org.url("/gmail/connect"), headers=build_org.headers["admin"])

    assert response.status_code == 503
    assert response.json() == {"detail": "integration is not configured"}
