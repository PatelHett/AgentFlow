"""Helpers shared by the ADR-013 integration tests."""

import uuid
from dataclasses import dataclass
from urllib.parse import parse_qs, urlparse

from auth_helpers import bearer, login, login_headers
from db_support import Builder
from fastapi.testclient import TestClient

ROLES = ("owner", "admin", "editor", "viewer")


@dataclass
class Org:
    id: uuid.UUID
    headers: dict[str, dict[str, str]]  # role -> auth headers
    user_ids: dict[str, uuid.UUID]

    def url(self, suffix: str = "") -> str:
        return f"/organizations/{self.id}/integrations{suffix}"


def enroll(client: TestClient, build: Builder, org: uuid.UUID, email: str, role: str) -> uuid.UUID:
    tokens = login(client, email)
    user_id = uuid.UUID(client.get("/auth/me", headers=bearer(tokens)).json()["user_id"])
    build.member(org, user_id, role)
    return user_id


def make_org(client: TestClient, build: Builder, tag: str) -> Org:
    org = build.org()
    user_ids = {
        role: enroll(client, build, org, f"{role}-{tag}@example.com", role) for role in ROLES
    }
    headers = {role: login_headers(client, f"{role}-{tag}@example.com") for role in ROLES}
    return Org(org, headers, user_ids)


def start_connect(client: TestClient, org: Org, role: str = "admin") -> tuple[str, str]:
    """Begin connecting Gmail; returns (authorization_url, state)."""
    response = client.post(org.url("/gmail/connect"), headers=org.headers[role])
    assert response.status_code == 200, response.text
    url: str = response.json()["authorization_url"]
    return url, parse_qs(urlparse(url).query)["state"][0]


def callback(client: TestClient, state: str, code: str = "good-code", **extra: str):  # type: ignore[no-untyped-def]
    params = {"state": state, "code": code, **extra}
    return client.get("/integrations/gmail/callback", params=params)


def connect(client: TestClient, org: Org, role: str = "admin") -> dict[str, str]:
    """Run the whole flow as `role` (a connection is personal: that person owns it)."""
    _, state = start_connect(client, org, role)
    response = callback(client, state)
    assert response.status_code == 200, response.text
    body: dict[str, str] = response.json()
    return body
