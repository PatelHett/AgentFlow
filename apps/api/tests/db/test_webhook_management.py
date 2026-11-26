"""ADR-028 acceptance: webhook management (roles, one-time secret, encrypted storage, isolation)."""

import base64

from db_support import Builder
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.orm import Session
from webhook_helpers import HookOrg, create_webhook, make_hook_org

from agentflow_integrations import SealedCredentials
from app.api.dependencies import get_cipher
from app.core.config import Settings


def test_admin_and_owner_create_and_the_secret_is_shown_once(
    client: TestClient, hooks: HookOrg
) -> None:
    for role in ("admin", "owner"):
        created = create_webhook(client, hooks, name=f"by-{role}", role=role)

        assert created["secret"].startswith("afwh_")
        assert created["url"].endswith(f"/hooks/{created['public_id']}")
        for reading in (
            client.get(hooks.url(f"/{created['id']}"), headers=hooks.headers[role]).json(),
            *client.get(hooks.url(), headers=hooks.headers[role]).json(),
        ):
            assert "secret" not in reading
            assert "encrypted_secret" not in reading
            assert "previous_encrypted_secret" not in reading


def test_editor_and_viewer_can_view_but_not_create_rotate_disable_or_delete(
    client: TestClient, hooks: HookOrg
) -> None:
    created = create_webhook(client, hooks)
    one = hooks.url(f"/{created['id']}")

    for role in ("editor", "viewer"):
        h = hooks.headers[role]
        create = client.post(
            hooks.url(), headers=h, json={"workflow_id": str(hooks.workflow), "name": "x"}
        )
        assert create.status_code == 403
        assert client.post(f"{one}/rotate", headers=h, json={}).status_code == 403
        assert client.post(f"{one}/disable", headers=h).status_code == 403
        assert client.post(f"{one}/enable", headers=h).status_code == 403
        assert client.delete(one, headers=h).status_code == 403
        assert client.get(one, headers=h).status_code == 200
        assert client.get(hooks.url(), headers=h).status_code == 200


def test_the_secret_is_at_least_32_random_bytes_and_stored_only_as_ciphertext(
    client: TestClient, hooks: HookOrg, session: Session, api_settings: Settings
) -> None:
    first = create_webhook(client, hooks, name="one")
    second = create_webhook(client, hooks, name="two")

    secret = first["secret"]
    assert len(base64.urlsafe_b64decode(secret.removeprefix("afwh_") + "=")) >= 32
    assert secret != second["secret"]
    ciphertext, key_id, previous = session.execute(
        text(
            "select encrypted_secret, encryption_key_id, previous_encrypted_secret "
            "from webhooks where id = :i"
        ),
        {"i": first["id"]},
    ).one()
    assert secret.encode() not in bytes(ciphertext)
    assert key_id == "test-key" and previous is None
    cipher = get_cipher(api_settings)
    assert cipher is not None
    assert cipher.decrypt_text(SealedCredentials(bytes(ciphertext), key_id)) == secret


def test_another_organizations_webhooks_are_not_found_and_cannot_be_targeted(
    client: TestClient,
    hooks: HookOrg,
    build: Builder,
) -> None:
    other = make_hook_org(client, build, "other")
    mine = create_webhook(client, hooks)

    foreign = other.url(f"/{mine['id']}")
    assert (
        client.get(other.url(f"/{mine['id']}"), headers=other.headers["admin"]).status_code == 404
    )
    assert (
        client.post(f"{foreign}/rotate", headers=other.headers["admin"], json={}).status_code == 404
    )
    assert client.post(f"{foreign}/disable", headers=other.headers["admin"]).status_code == 404
    assert client.delete(foreign, headers=other.headers["admin"]).status_code == 404
    start = client.post(
        other.url(),
        headers=other.headers["admin"],
        json={"workflow_id": str(hooks.workflow), "name": "steal"},
    )
    assert start.status_code == 404
    assert client.get(other.url(), headers=other.headers["admin"]).json() == []
