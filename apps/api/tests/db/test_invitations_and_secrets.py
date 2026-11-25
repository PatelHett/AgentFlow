"""Seam 4: invitations (single-use, expiring, hashed) and secrets (never exposed)."""

import hashlib
import re
import uuid
from pathlib import Path
from typing import Any

import pytest
from auth_helpers import bearer, login, login_headers
from db_support import TEST_SIGNING_KEY, Builder, FakeClock
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.orm import Session

REPO_ROOT = Path(__file__).resolve().parents[4]


@pytest.fixture
def org_owner(client: TestClient, build: Builder) -> tuple[uuid.UUID, dict[str, str]]:
    org = build.org()
    owner_id = client.get("/auth/me", headers=login_headers(client, "owner@example.com")).json()[
        "user_id"
    ]
    build.member(org, uuid.UUID(owner_id), "owner")
    return org, login_headers(client, "owner@example.com")


def invite(
    client: TestClient, org: uuid.UUID, headers: dict[str, str], email: str, role: str = "editor"
) -> dict[str, Any]:
    response = client.post(
        f"/organizations/{org}/invitations", headers=headers, json={"email": email, "role": role}
    )
    assert response.status_code == 201, response.text
    body: dict[str, Any] = response.json()
    return body


def accept(client: TestClient, email: str, token: str) -> Any:  # noqa: ANN401
    return client.post(
        "/invitations/accept", headers=login_headers(client, email), json={"token": token}
    )


def test_accepting_an_invitation_creates_the_membership_with_the_invited_role(
    client: TestClient, org_owner: tuple[uuid.UUID, dict[str, str]]
) -> None:
    org, owner = org_owner
    token = invite(client, org, owner, "newbie@example.com", "viewer")["token"]

    accepted = accept(client, "newbie@example.com", token)

    assert accepted.status_code == 200
    assert accepted.json() == {"organization_id": str(org), "role": "viewer"}
    newbie = login_headers(client, "newbie@example.com")
    assert client.get(f"/organizations/{org}/workflows", headers=newbie).status_code == 200
    assert (
        client.post(
            f"/organizations/{org}/projects", headers=newbie, json={"name": "p"}
        ).status_code
        == 403
    )


def test_an_invitation_token_works_only_once(
    client: TestClient, org_owner: tuple[uuid.UUID, dict[str, str]]
) -> None:
    org, owner = org_owner
    token = invite(client, org, owner, "newbie@example.com")["token"]

    first = accept(client, "newbie@example.com", token)
    second = accept(client, "newbie@example.com", token)
    other_user = accept(client, "someone-else@example.com", token)

    assert first.status_code == 200
    assert second.status_code == 400
    assert other_user.status_code == 400


def test_an_invitation_expires(
    client: TestClient, clock: FakeClock, org_owner: tuple[uuid.UUID, dict[str, str]]
) -> None:
    org, owner = org_owner
    token = invite(client, org, owner, "newbie@example.com")["token"]

    clock.advance(days=8)
    late = accept(client, "newbie@example.com", token)

    assert late.status_code == 400


def test_an_invitation_is_only_usable_by_the_invited_email(
    client: TestClient, org_owner: tuple[uuid.UUID, dict[str, str]]
) -> None:
    org, owner = org_owner
    token = invite(client, org, owner, "newbie@example.com")["token"]

    stolen = accept(client, "thief@example.com", token)
    rightful = accept(client, "newbie@example.com", token)

    assert stolen.status_code == 400
    assert rightful.status_code == 200


def test_unknown_revoked_and_superseded_tokens_are_rejected(
    client: TestClient, org_owner: tuple[uuid.UUID, dict[str, str]]
) -> None:
    org, owner = org_owner
    superseded = invite(client, org, owner, "a@example.com")["token"]
    invite(client, org, owner, "a@example.com")
    revoked = invite(client, org, owner, "b@example.com")
    client.delete(f"/organizations/{org}/invitations/{revoked['id']}", headers=owner)

    assert accept(client, "a@example.com", superseded).status_code == 400
    assert accept(client, "b@example.com", revoked["token"]).status_code == 400
    assert accept(client, "a@example.com", "never-issued").status_code == 400


def test_accepting_requires_authentication(client: TestClient) -> None:
    assert client.post("/invitations/accept", json={"token": "x"}).status_code == 401


def test_only_the_token_hash_is_stored(
    client: TestClient, session: Session, org_owner: tuple[uuid.UUID, dict[str, str]]
) -> None:
    org, owner = org_owner
    created = invite(client, org, owner, "newbie@example.com")
    token = created["token"]

    row = (
        session.execute(
            text("select * from organization_invitations where id = :i"), {"i": created["id"]}
        )
        .mappings()
        .one()
    )

    assert row["token_hash"] == hashlib.sha256(token.encode()).hexdigest()
    assert token not in {str(v) for v in row.values()}


def test_listing_invitations_never_reveals_tokens_or_hashes(
    client: TestClient, org_owner: tuple[uuid.UUID, dict[str, str]]
) -> None:
    org, owner = org_owner
    created = invite(client, org, owner, "newbie@example.com")

    listing = client.get(f"/organizations/{org}/invitations", headers=owner)

    assert listing.status_code == 200
    assert created["token"] not in listing.text
    assert "token" not in listing.text


def test_refresh_tokens_are_stored_only_as_hashes(client: TestClient, session: Session) -> None:
    tokens = login(client)

    stored = session.execute(text("select refresh_token_hash from auth_sessions")).scalars().all()

    assert stored == [hashlib.sha256(tokens["refresh_token"].encode()).hexdigest()]


def test_no_response_exposes_the_signing_key_or_stored_hashes(
    client: TestClient, session: Session, org_owner: tuple[uuid.UUID, dict[str, str]]
) -> None:
    org, owner = org_owner
    tokens = login(client)
    created = invite(client, org, owner, "newbie@example.com")
    hashes = (
        session.execute(
            text(
                "select refresh_token_hash from auth_sessions "
                "union select token_hash from organization_invitations"
            )
        )
        .scalars()
        .all()
    )
    responses = [
        client.post("/auth/login", json={"credential": "dev:alice@example.com:A"}),
        client.post("/auth/login", json={"credential": "bad"}),
        client.get("/auth/me", headers=bearer(tokens)),
        client.get("/auth/me"),
        client.get(f"/organizations/{org}/members", headers=owner),
        client.get(f"/organizations/{org}/invitations", headers=owner),
        client.get("/openapi.json"),
        client.get("/health"),
    ]

    for response in responses:
        assert TEST_SIGNING_KEY not in response.text
        assert not any(h in response.text for h in hashes)
    assert hashes
    assert created["token"] not in "".join(r.text for r in responses[4:])


def test_frontend_sources_contain_no_secrets() -> None:
    frontend_roots = [REPO_ROOT / "apps" / "web", REPO_ROOT / "packages"]
    skip = {"node_modules", ".next", "dist", "coverage", "__pycache__", ".venv"}
    suffixes = {".ts", ".tsx", ".js", ".mjs", ".cjs", ".json", ".css", ".html", ".env"}
    secret_names = re.compile(r"SIGNING_KEY|AUTH_SECRET|REFRESH_TOKEN_SECRET", re.IGNORECASE)
    public_secret = re.compile(r"NEXT_PUBLIC_\w*(SECRET|KEY|TOKEN|PASSWORD)", re.IGNORECASE)
    key_literals = [TEST_SIGNING_KEY]

    offenders = []
    for root in frontend_roots:
        for path in root.rglob("*"):
            if (
                not path.is_file()
                or path.suffix not in suffixes
                or skip & set(path.relative_to(REPO_ROOT).parts)
            ):
                continue
            content = path.read_text(errors="ignore")
            if (
                secret_names.search(content)
                or public_secret.search(content)
                or any(k in content for k in key_literals)
            ):
                offenders.append(str(path.relative_to(REPO_ROOT)))

    assert offenders == []


def test_env_example_ships_no_signing_key_value() -> None:
    lines = (REPO_ROOT / ".env.example").read_text().splitlines()

    entry = [ln for ln in lines if ln.startswith("AGENTFLOW_AUTH_SIGNING_KEY=")]

    assert entry == ["AGENTFLOW_AUTH_SIGNING_KEY="]
