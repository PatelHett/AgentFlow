"""Security headers, CORS policy and request size limits, tested with real HTTP requests."""

from collections.abc import Iterator

from fastapi.testclient import TestClient

from app.api.dependencies import get_settings
from app.core.config import Settings
from app.main import create_app

ALLOWED = "https://app.example.org"


def client_for(**overrides: object) -> TestClient:
    settings = Settings(_env_file=None, database_url=None, **overrides)  # type: ignore[arg-type]
    app = create_app(settings)
    app.dependency_overrides[get_settings] = lambda: settings
    return TestClient(app)


def test_every_response_carries_the_security_headers() -> None:
    response = client_for().get("/health")

    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["x-frame-options"] == "DENY"
    assert response.headers["referrer-policy"] == "no-referrer"
    assert response.headers["content-security-policy"] == (
        "default-src 'none'; frame-ancestors 'none'; base-uri 'none'"
    )
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["cross-origin-resource-policy"] == "same-origin"
    assert "strict-transport-security" not in response.headers  # plain HTTP: no HSTS


def test_error_responses_carry_the_headers_too() -> None:
    response = client_for().get("/does-not-exist")

    assert response.status_code == 404
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["x-frame-options"] == "DENY"


def test_hsts_is_sent_only_when_enabled_behind_tls() -> None:
    response = client_for(hsts_enabled=True).get("/health")

    assert response.headers["strict-transport-security"] == ("max-age=63072000; includeSubDomains")


def test_server_identity_is_not_advertised() -> None:
    assert "server" not in client_for().get("/health").headers


def test_no_cors_headers_without_an_allow_list() -> None:
    response = client_for().get("/health", headers={"Origin": ALLOWED})

    assert "access-control-allow-origin" not in response.headers


def test_an_allowed_origin_is_echoed_never_a_wildcard() -> None:
    client = client_for(cors_allowed_origins=f"{ALLOWED}, https://other.example.org")

    response = client.get("/health", headers={"Origin": ALLOWED})

    assert response.headers["access-control-allow-origin"] == ALLOWED
    assert response.headers["vary"].lower().count("origin") >= 1


def test_a_foreign_origin_gets_no_cors_headers() -> None:
    client = client_for(cors_allowed_origins=ALLOWED)

    response = client.get("/health", headers={"Origin": "https://evil.example.com"})

    assert "access-control-allow-origin" not in response.headers


def test_preflight_from_an_allowed_origin_lists_only_needed_methods_and_headers() -> None:
    client = client_for(cors_allowed_origins=ALLOWED)

    response = client.options(
        "/organizations",
        headers={
            "Origin": ALLOWED,
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "authorization,content-type",
        },
    )

    assert response.status_code == 200
    assert response.headers["access-control-allow-origin"] == ALLOWED
    assert "*" not in response.headers["access-control-allow-methods"]
    assert "access-control-allow-credentials" not in response.headers  # bearer tokens, no cookies


def test_preflight_from_a_foreign_origin_is_refused() -> None:
    client = client_for(cors_allowed_origins=ALLOWED)

    response = client.options(
        "/organizations",
        headers={"Origin": "https://evil.example.com", "Access-Control-Request-Method": "POST"},
    )

    assert response.status_code == 400
    assert "access-control-allow-origin" not in response.headers


def test_a_body_larger_than_the_limit_is_rejected_by_content_length() -> None:
    client = client_for(max_request_bytes=1024)

    response = client.post("/auth/login", content=b"x" * 2048)

    assert response.status_code == 413
    assert response.json() == {"detail": "request body too large"}
    assert response.headers["x-content-type-options"] == "nosniff"


def test_a_streamed_body_larger_than_the_limit_is_rejected_without_a_content_length() -> None:
    client = client_for(max_request_bytes=1024)

    def chunks() -> Iterator[bytes]:
        for _ in range(8):
            yield b"x" * 512

    response = client.post("/auth/login", content=chunks())

    assert response.status_code == 413


def test_a_body_within_the_limit_reaches_the_application() -> None:
    client = client_for(max_request_bytes=1024)

    response = client.post("/auth/login", json={"credential": "dev:a@example.org"})

    assert response.status_code != 413
