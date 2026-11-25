"""HTTP helpers shared by the authentication and authorization tests."""

from typing import Any

from fastapi.testclient import TestClient


def login(client: TestClient, email: str = "alice@example.com") -> dict[str, Any]:
    response = client.post("/auth/login", json={"credential": f"dev:{email}:Test User"})
    assert response.status_code == 200, response.text
    body: dict[str, Any] = response.json()
    return body


def bearer(tokens: dict[str, Any]) -> dict[str, str]:
    return {"Authorization": f"Bearer {tokens['access_token']}"}


def login_headers(client: TestClient, email: str) -> dict[str, str]:
    return bearer(login(client, email))
