"""ADR-023 owner extension: organization-level LLM provider settings over HTTP.

Real auth + database; the provider endpoint is a fake (httpx MockTransport), so no network and no
real key is ever used. The API key is write-only: no response, audit entry or log carries it.
"""

import json
import logging
from collections.abc import Callable
from typing import Any

import httpx
import pytest
from db_support import Builder
from fastapi.testclient import TestClient
from integration_helpers import Org, make_org
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from test_workflow_generation_endpoint import PROPOSAL

from agentflow_integrations import CredentialCipher, SealedCredentials
from app.api.dependencies import get_llm_http_client, get_settings
from app.core.config import Settings

KEY = "gsk-live-looking-secret-0123456789"
GROQ = {
    "name": "Groq",
    "type": "openai_compatible",
    "base_url": "https://api.groq.com/openai/v1",
    "default_model": "llama-3.3-70b-versatile",
    "api_key": KEY,
}

Handler = Callable[[httpx.Request], httpx.Response]


def _url(org: Org, suffix: str = "") -> str:
    return f"/organizations/{org.id}/llm-providers{suffix}"


class Upstream(list[httpx.Request]):
    """Requests the fake provider received; set ``handler`` to script its answer."""

    handler: Handler | None = None


def _ok(_r: httpx.Request) -> httpx.Response:
    return httpx.Response(
        200,
        json={
            "model": "llama-3.3-70b-versatile",
            "choices": [{"message": {"role": "assistant", "content": "OK"}}],
            "usage": {"prompt_tokens": 3, "completion_tokens": 1},
        },
    )


@pytest.fixture
def upstream(client: TestClient) -> Upstream:
    """A fake OpenAI-compatible server standing in for Groq (no network)."""
    seen = Upstream()

    def handle(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return (seen.handler or _ok)(request)

    http = httpx.AsyncClient(transport=httpx.MockTransport(handle))
    client.app.dependency_overrides[get_llm_http_client] = lambda: http  # type: ignore[attr-defined]
    return seen


def _create(client: TestClient, org: Org, role: str = "admin", **overrides: Any) -> dict[str, Any]:
    response = client.post(_url(org), json={**GROQ, **overrides}, headers=org.headers[role])
    assert response.status_code == 201, response.text
    body: dict[str, Any] = response.json()
    return body


def test_admins_create_a_provider_and_the_key_is_never_returned(
    client: TestClient, build_org: Org
) -> None:
    created = _create(client, build_org)

    assert created["name"] == "Groq"
    assert created["has_key"] is True
    assert "api_key" not in created
    everything = [
        json.dumps(created),
        client.get(_url(build_org), headers=build_org.headers["viewer"]).text,
        client.get(_url(build_org, f"/{created['id']}"), headers=build_org.headers["viewer"]).text,
    ]
    assert all(KEY not in text for text in everything)


@pytest.mark.parametrize("role", ["owner", "admin"])
def test_owners_and_admins_may_write(client: TestClient, build_org: Org, role: str) -> None:
    created = _create(client, build_org, role, name=f"By {role}")

    patched = client.patch(
        _url(build_org, f"/{created['id']}"),
        json={"default_model": "llama-3.1-8b-instant"},
        headers=build_org.headers[role],
    )
    deleted = client.delete(_url(build_org, f"/{created['id']}"), headers=build_org.headers[role])

    assert patched.status_code == 200
    assert patched.json()["default_model"] == "llama-3.1-8b-instant"
    assert deleted.status_code == 204


@pytest.mark.parametrize("role", ["editor", "viewer"])
def test_other_members_can_list_but_not_write_or_test(
    client: TestClient, build_org: Org, role: str
) -> None:
    created = _create(client, build_org)
    headers = build_org.headers[role]

    assert client.get(_url(build_org), headers=headers).status_code == 200
    assert client.post(_url(build_org), json=GROQ, headers=headers).status_code == 403
    item = _url(build_org, f"/{created['id']}")
    assert client.patch(item, json={"enabled": False}, headers=headers).status_code == 403
    assert client.delete(item, headers=headers).status_code == 403
    assert client.post(item + "/test", headers=headers).status_code == 403


def test_the_key_is_stored_encrypted_with_its_key_id_and_replaced_on_update(
    client: TestClient, build_org: Org, session: Session, api_settings: Settings
) -> None:
    created = _create(client, build_org)

    def stored() -> tuple[bytes, str]:
        row = session.execute(
            text("select encrypted_api_key, encryption_key_id from llm_provider_configs")
        ).one()
        return bytes(row[0]), row[1]

    ciphertext, key_id = stored()
    assert KEY.encode() not in ciphertext
    assert key_id == "test-key"
    assert api_settings.encryption_keys is not None
    cipher = CredentialCipher.from_setting(api_settings.encryption_keys.get_secret_value())
    assert cipher.decrypt_text(SealedCredentials(ciphertext, key_id)) == KEY

    client.patch(
        _url(build_org, f"/{created['id']}"),
        json={"api_key": "gsk-rotated"},
        headers=build_org.headers["admin"],
    )
    assert cipher.decrypt_text(SealedCredentials(*(stored()[0], key_id))) == "gsk-rotated"
    # editing other fields keeps the stored key
    client.patch(
        _url(build_org, f"/{created['id']}"),
        json={"name": "Renamed"},
        headers=build_org.headers["admin"],
    )
    assert cipher.decrypt_text(SealedCredentials(*(stored()[0], key_id))) == "gsk-rotated"


def test_saving_a_key_without_an_encryption_key_is_refused_with_a_clear_error(
    client: TestClient, build_org: Org, api_settings: Settings
) -> None:
    client.app.dependency_overrides[get_settings] = lambda: api_settings.model_copy(  # type: ignore[attr-defined]
        update={"encryption_keys": None}
    )

    refused = client.post(_url(build_org), json=GROQ, headers=build_org.headers["admin"])
    keyless = client.post(
        _url(build_org),
        json={**GROQ, "api_key": None, "name": "No key"},
        headers=build_org.headers["admin"],
    )

    assert refused.status_code == 503
    assert "AGENTFLOW_ENCRYPTION_KEYS" in refused.json()["detail"]
    assert KEY not in refused.text
    assert keyless.status_code == 201  # a keyless provider needs no encryption


def test_organizations_are_isolated(client: TestClient, build: Builder) -> None:
    org_a, org_b = make_org(client, build, "a"), make_org(client, build, "b")
    created = _create(client, org_a)

    assert client.get(_url(org_b), headers=org_b.headers["admin"]).json() == []
    # B's admin addressing A's organization or A's row through B's own URL
    assert client.get(_url(org_a), headers=org_b.headers["admin"]).status_code == 404
    assert client.post(_url(org_a), json=GROQ, headers=org_b.headers["admin"]).status_code == 404
    item_in_b = _url(org_b, f"/{created['id']}")
    assert client.get(item_in_b, headers=org_b.headers["admin"]).status_code == 404
    assert (
        client.patch(item_in_b, json={"enabled": False}, headers=org_b.headers["admin"]).status_code
        == 404
    )
    assert client.delete(item_in_b, headers=org_b.headers["admin"]).status_code == 404
    assert client.post(item_in_b + "/test", headers=org_b.headers["admin"]).status_code == 404
    assert client.get(_url(org_a), headers=org_a.headers["viewer"]).json()[0]["id"] == created["id"]


def test_create_update_and_delete_are_audited_without_the_key(
    client: TestClient, build_org: Org, session: Session
) -> None:
    created = _create(client, build_org)
    client.patch(
        _url(build_org, f"/{created['id']}"),
        json={"api_key": "gsk-new", "enabled": False},
        headers=build_org.headers["admin"],
    )
    client.delete(_url(build_org, f"/{created['id']}"), headers=build_org.headers["admin"])

    rows = session.execute(
        text(
            "select action, details::text from audit_logs "
            "where resource_type = 'llm_provider' order by created_at"
        )
    ).all()

    assert [r[0] for r in rows] == [
        "llm_provider.create",
        "llm_provider.update",
        "llm_provider.delete",
    ]
    assert all(KEY not in r[1] and "gsk-new" not in r[1] for r in rows)
    assert '"api_key_changed": true' in rows[1][1]


def test_presets_offer_groq_and_openrouter_base_urls_for_every_member(
    client: TestClient, build_org: Org
) -> None:
    response = client.get(_url(build_org, "/presets"), headers=build_org.headers["viewer"])

    presets = {p["id"]: p for p in response.json()}
    assert presets["groq"]["base_url"] == "https://api.groq.com/openai/v1"
    assert presets["openrouter"]["base_url"] == "https://openrouter.ai/api/v1"
    assert presets["groq"]["type"] == "openai_compatible"
    assert presets["groq"]["default_model"]  # editable suggestion, not enforced


def test_setting_a_default_unsets_the_previous_one(client: TestClient, build_org: Org) -> None:
    first = _create(client, build_org, name="One", is_default=True)
    second = _create(client, build_org, name="Two")
    assert first["is_default"] is True and second["is_default"] is False

    client.patch(
        _url(build_org, f"/{second['id']}"),
        json={"is_default": True},
        headers=build_org.headers["admin"],
    )

    listed = {
        p["name"]: p["is_default"]
        for p in client.get(_url(build_org), headers=build_org.headers["viewer"]).json()
    }
    assert listed == {"One": False, "Two": True}


@pytest.mark.parametrize(
    "bad",
    [
        {"base_url": "ftp://x"},
        {"base_url": "https://user:pw@api.example/v1"},
        {"base_url": ""},
        {"default_model": ""},
        {"type": "nonsense"},
        {"name": ""},
    ],
)
def test_invalid_input_is_rejected(client: TestClient, build_org: Org, bad: dict[str, str]) -> None:
    response = client.post(
        _url(build_org), json={**GROQ, **bad}, headers=build_org.headers["admin"]
    )

    assert response.status_code == 422
    assert KEY not in response.text  # validation errors do not echo the key


def test_duplicate_names_conflict(client: TestClient, build_org: Org) -> None:
    _create(client, build_org)

    again = client.post(_url(build_org), json=GROQ, headers=build_org.headers["admin"])

    assert again.status_code == 409


def test_test_connection_makes_one_tiny_call_and_reports_ok(
    client: TestClient, build_org: Org, upstream: Upstream
) -> None:
    created = _create(client, build_org)

    result = client.post(
        _url(build_org, f"/{created['id']}/test"), headers=build_org.headers["admin"]
    )

    assert result.status_code == 200
    assert result.json()["ok"] is True
    assert len(upstream) == 1
    sent = upstream[0]
    assert str(sent.url) == "https://api.groq.com/openai/v1/chat/completions"
    assert sent.headers["authorization"] == f"Bearer {KEY}"
    assert json.loads(sent.content)["max_tokens"] <= 16
    assert KEY not in result.text


def test_test_connection_reports_errors_without_leaking_the_key(
    client: TestClient, build_org: Org, upstream: Upstream, caplog: pytest.LogCaptureFixture
) -> None:
    upstream.handler = lambda _r: httpx.Response(
        401, json={"error": {"message": f"Invalid API key {KEY}"}}
    )
    created = _create(client, build_org)

    with caplog.at_level(logging.DEBUG):
        result = client.post(
            _url(build_org, f"/{created['id']}/test"), headers=build_org.headers["admin"]
        )

    assert result.status_code == 200
    assert result.json()["ok"] is False
    assert "401" in result.json()["error"]
    assert KEY not in result.text
    assert KEY not in caplog.text


def test_the_organization_default_is_used_by_the_workflow_generator(
    client: TestClient, build_org: Org, upstream: Upstream
) -> None:
    upstream.handler = lambda _r: httpx.Response(
        200,
        json={
            "model": "llama-3.3-70b-versatile",
            "choices": [{"message": {"role": "assistant", "content": PROPOSAL}}],
            "usage": {"prompt_tokens": 5, "completion_tokens": 5},
        },
    )
    _create(client, build_org, is_default=True)

    response = client.post(
        f"/organizations/{build_org.id}/workflows/generate",
        json={"description": "Summarize each new email"},
        headers=build_org.headers["editor"],
    )

    assert response.status_code == 200, response.text
    assert upstream[0].headers["authorization"] == f"Bearer {KEY}"
    assert str(upstream[0].url).startswith("https://api.groq.com/openai/v1/")


def test_a_disabled_provider_is_not_used(
    client: TestClient, build_org: Org, upstream: Upstream
) -> None:
    created = _create(client, build_org, is_default=True)
    disabled = client.patch(
        _url(build_org, f"/{created['id']}"),
        json={"enabled": False},
        headers=build_org.headers["admin"],
    )
    assert disabled.json()["is_default"] is False  # disabling the default clears it

    response = client.post(
        f"/organizations/{build_org.id}/workflows/generate",
        json={"description": "Summarize each new email"},
        headers=build_org.headers["editor"],
    )

    assert response.status_code == 503  # falls through to the (unconfigured) environment
    assert upstream == []


def test_database_allows_one_default_per_organization_and_pairs_key_with_key_id(
    client: TestClient, build_org: Org, session: Session
) -> None:
    _create(client, build_org, is_default=True)

    with pytest.raises(IntegrityError), session.begin_nested():
        session.execute(
            text(
                "insert into llm_provider_configs (organization_id, name, type, is_default, "
                "enabled, created_by_id) select organization_id, 'x', 'mock', true, true, "
                "created_by_id from llm_provider_configs limit 1"
            )
        )
    with pytest.raises(IntegrityError), session.begin_nested():
        session.execute(
            text(
                "insert into llm_provider_configs (organization_id, name, type, is_default, "
                "enabled, created_by_id, encrypted_api_key) select organization_id, 'y', 'mock', "
                "false, true, created_by_id, '\\x00' from llm_provider_configs limit 1"
            )
        )
