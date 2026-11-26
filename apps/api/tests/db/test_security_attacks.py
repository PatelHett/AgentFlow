"""ADR-018 attack-style tests against the real app and database (seam 1 of the security suite).

The route inventory comes from the OpenAPI schema, so a new route is covered automatically: it
must either require credentials and stay inside its tenant, or be added to the reviewed allow-list
below on purpose.
"""

import base64
import io
import json
import logging
import re
import time
import uuid
from collections.abc import Iterator
from typing import Any, cast

import jwt
import pytest
from auth_helpers import bearer, login
from billing_helpers import WEBHOOK_URL, deliver, event_body, signature
from db_support import TEST_SIGNING_KEY, TEST_WEBHOOK_SECRET, Builder, FakeClock
from fastapi import FastAPI
from fastapi.testclient import TestClient
from integration_helpers import Org, callback, make_org, start_connect
from sqlalchemy.orm import Session

from agentflow_execution.json_logging import configure_logging
from app.api.dependencies import get_clock, get_db_session, get_settings
from app.core.config import Settings
from app.main import create_app

# --- the reviewed list of routes that are reachable without a bearer token ---------------------
# Each entry says why. Anything else answering without credentials is a security bug.
PUBLIC_ROUTES: dict[tuple[str, str], str] = {
    ("GET", "/health"): "liveness probe, returns no data about tenants",
    ("POST", "/auth/login"): "how a token is obtained (provider credential)",
    ("POST", "/auth/refresh"): "how a token is renewed (refresh token)",
    ("POST", "/billing/webhooks/{provider}"): "authenticated by the provider's HMAC signature",
    ("POST", "/hooks/{public_id}"): "authenticated by the webhook's request signature (ADR-028)",
    ("GET", "/integrations/{provider}/callback"): "authenticated by the single-use OAuth state",
}
METHODS = ("get", "post", "put", "patch", "delete")


def operations(app: FastAPI) -> list[tuple[str, str]]:
    schema = app.openapi()
    return [
        (method.upper(), path)
        for path, item in schema["paths"].items()
        for method in item
        if method in METHODS
    ]


def concrete(path: str, **fixed: str) -> str:
    """Fill path parameters: ``fixed`` by name, a random UUID for the rest ({provider} -> gmail)."""

    def fill(match: re.Match[str]) -> str:
        name = match.group(1)
        if name in fixed:
            return fixed[name]
        return "gmail" if name == "provider" else str(uuid.uuid4())

    return re.sub(r"\{(\w+)\}", fill, path)


def call(client: TestClient, method: str, url: str, headers: dict[str, str] | None = None) -> Any:  # noqa: ANN401
    kwargs: dict[str, Any] = {"headers": headers or {}}
    if method in {"POST", "PUT", "PATCH"}:
        kwargs["json"] = {}
    return client.request(method, url, **kwargs)


@pytest.fixture
def app(client: TestClient) -> FastAPI:
    return cast(FastAPI, client.app)


# --- 1. authentication bypass --------------------------------------------------------------------


def test_the_public_route_list_is_exactly_the_routes_without_a_security_requirement(
    app: FastAPI,
) -> None:
    schema = app.openapi()
    unsecured = {
        (method.upper(), path)
        for path, item in schema["paths"].items()
        for method, op in item.items()
        if method in METHODS and not op.get("security")
    }
    # The OAuth callback accepts an optional bearer (to bind the browser to its user) but is
    # authenticated by the state, so it lists a security scheme and is allow-listed explicitly.
    declared_public = set(PUBLIC_ROUTES)
    assert unsecured <= declared_public, (
        f"unreviewed unauthenticated routes: {unsecured - declared_public}"
    )
    assert declared_public <= set(operations(app)), "stale entry in the public allow-list"


def test_every_route_outside_the_allow_list_rejects_a_request_without_credentials(
    client: TestClient, app: FastAPI
) -> None:
    protected = [(m, p) for m, p in operations(app) if (m, p) not in PUBLIC_ROUTES]
    assert len(protected) > 30  # the inventory is real, not empty

    failures = []
    for method, path in protected:
        response = call(client, method, concrete(path))
        if response.status_code != 401:
            failures.append((method, path, response.status_code))

    assert failures == []


@pytest.mark.parametrize(
    "header",
    [
        "Bearer",
        "Bearer ",
        "Bearer not-a-jwt",
        "Basic YWxpY2U6cGFzc3dvcmQ=",
        "Bearer " + "a" * 5000,
        "bearer null",
    ],
)
def test_malformed_credentials_are_rejected_on_every_protected_route(
    client: TestClient, app: FastAPI, header: str
) -> None:
    protected = [(m, p) for m, p in operations(app) if (m, p) not in PUBLIC_ROUTES]
    codes = {
        call(client, m, concrete(p), {"Authorization": header}).status_code for m, p in protected
    }

    assert codes == {401}


def forge(payload: dict[str, Any], key: str, algorithm: str = "HS256") -> str:
    return jwt.encode(payload, key, algorithm=algorithm)


def valid_claims(tokens: dict[str, Any], clock: FakeClock, **changes: Any) -> dict[str, Any]:  # noqa: ANN401
    claims = jwt.decode(
        tokens["access_token"],
        TEST_SIGNING_KEY,
        algorithms=["HS256"],
        options={"verify_exp": False, "verify_aud": False, "verify_iat": False},
    )
    claims.update(changes)
    return claims


def test_forged_and_tampered_tokens_are_rejected(client: TestClient, clock: FakeClock) -> None:
    tokens = login(client)
    good = tokens["access_token"]
    header, payload, sig = good.split(".")
    none_alg = base64.urlsafe_b64encode(b'{"alg":"none","typ":"JWT"}').rstrip(b"=").decode()
    claims = valid_claims(tokens, clock)
    other_user = json.dumps({**claims, "sub": str(uuid.uuid4())}).encode()
    swapped = base64.urlsafe_b64encode(other_user).rstrip(b"=").decode()
    attacks = {
        "wrong signing key": forge(claims, "x" * 48),
        "algorithm none": f"{none_alg}.{payload}.",
        "truncated signature": f"{header}.{payload}.{sig[:-4]}",
        "payload swapped": f"{header}.{swapped}.{sig}",
        "expired": forge({**claims, "exp": int(clock.now.timestamp()) - 10}, TEST_SIGNING_KEY),
        "other issuer": forge({**claims, "iss": "someone-else"}, TEST_SIGNING_KEY),
    }

    for name, token in attacks.items():
        response = client.get("/auth/me", headers={"Authorization": f"Bearer {token}"})
        assert response.status_code == 401, name
    assert client.get("/auth/me", headers=bearer(tokens)).status_code == 200  # control


def test_a_logged_out_session_and_a_reused_refresh_token_stop_working(client: TestClient) -> None:
    first = login(client, "rotate@example.com")
    rotated = client.post("/auth/refresh", json={"refresh_token": first["refresh_token"]})
    assert rotated.status_code == 200

    replay = client.post("/auth/refresh", json={"refresh_token": first["refresh_token"]})
    assert replay.status_code == 401

    # Reuse revokes the whole session (ADR-004): the rotated-to token dies with it.
    second = rotated.json()
    assert client.get("/auth/me", headers=bearer(second)).status_code == 401
    assert (
        client.post("/auth/refresh", json={"refresh_token": second["refresh_token"]}).status_code
        == 401
    )

    third = login(client, "logout@example.com")
    assert client.post("/auth/logout", headers=bearer(third)).status_code == 204
    assert client.get("/auth/me", headers=bearer(third)).status_code == 401
    after_logout = client.post("/auth/refresh", json={"refresh_token": third["refresh_token"]})
    assert after_logout.status_code == 401


def test_credentials_in_cookies_or_query_strings_are_not_accepted(client: TestClient) -> None:
    tokens = login(client)
    token = tokens["access_token"]

    client.cookies.set("af_access", token)
    client.cookies.set("access_token", token)
    by_cookie = client.get("/auth/me")
    client.cookies.clear()
    by_query = client.get("/auth/me", params={"access_token": token, "token": token})

    assert by_cookie.status_code == 401  # the API is bearer-only: no ambient credentials (CSRF)
    assert by_query.status_code == 401


# --- 2. cross-tenant access ----------------------------------------------------------------------


@pytest.fixture
def two_orgs(client: TestClient, build: Builder) -> tuple[Org, Org]:
    return make_org(client, build, "a"), make_org(client, build, "b")


def test_no_organization_scoped_route_works_across_tenants(
    client: TestClient, app: FastAPI, two_orgs: tuple[Org, Org]
) -> None:
    mine, theirs = two_orgs
    scoped = [(m, p) for m, p in operations(app) if "{organization_id}" in p]
    assert len(scoped) > 30

    failures = []
    for method, path in scoped:
        url = concrete(path, organization_id=str(theirs.id))
        response = call(client, method, url, mine.headers["owner"])
        if response.status_code != 404:
            failures.append((method, path, response.status_code))

    assert failures == []


def test_own_organization_routes_do_work_for_the_same_user(
    client: TestClient, two_orgs: tuple[Org, Org]
) -> None:
    mine, _ = two_orgs  # control: the previous test fails for the right reason

    assert (
        client.get(f"/organizations/{mine.id}/workflows", headers=mine.headers["owner"]).status_code
        == 200
    )


def test_foreign_resource_ids_inside_the_callers_own_organization_are_not_found(
    client: TestClient, build: Builder, two_orgs: tuple[Org, Org]
) -> None:
    mine, theirs = two_orgs
    project = build.project(theirs.id)
    workflow = build.workflow(theirs.id, project)
    version = build.version(theirs.id, workflow)
    execution = build.execution(theirs.id, workflow, version)
    connection = build.connection(theirs.id, theirs.user_ids["owner"])
    approval = build.approval(theirs.id, execution)
    base = f"/organizations/{mine.id}"
    attacks = [
        ("GET", f"{base}/workflows/{workflow}"),
        ("PATCH", f"{base}/workflows/{workflow}"),
        ("DELETE", f"{base}/workflows/{workflow}"),
        ("GET", f"{base}/executions/{execution}"),
        ("GET", f"{base}/executions/{execution}/steps"),
        ("GET", f"{base}/executions/{execution}/logs"),
        ("POST", f"{base}/executions/{execution}/stream-token"),
        ("POST", f"{base}/executions/{execution}/cancel"),
        ("GET", f"{base}/integrations/{connection}"),
        ("DELETE", f"{base}/integrations/{connection}"),
        ("POST", f"{base}/integrations/{connection}/check"),
        ("GET", f"{base}/approvals/{approval}"),
        ("POST", f"{base}/approvals/{approval}/approve"),
    ]

    results = {
        (m, u.removeprefix(base)): call(client, m, u, mine.headers["owner"]).status_code
        for m, u in attacks
    }

    assert {k: v for k, v in results.items() if v not in (404, 405)} == {}


def test_a_viewer_cannot_use_a_privileged_route_even_in_their_own_organization(
    client: TestClient, two_orgs: tuple[Org, Org]
) -> None:
    mine, _ = two_orgs
    viewer = mine.headers["viewer"]

    denied = client.post(f"/organizations/{mine.id}/integrations/gmail/connect", headers=viewer)

    assert denied.status_code == 403


# --- 3. OAuth state and webhook abuse -----------------------------------------------------------


def test_forged_replayed_and_swapped_oauth_states_do_not_connect_anything(
    client: TestClient, two_orgs: tuple[Org, Org]
) -> None:
    mine, theirs = two_orgs
    _, state = start_connect(client, mine, "admin")

    forged = [
        callback(client, s) for s in ("", "x", "A" * 255, state[:-1], state + "x", state.upper())
    ]
    assert {r.status_code for r in forged} <= {400, 422}

    # Someone else's browser session cannot complete my flow.
    stolen = client.get(
        "/integrations/gmail/callback",
        params={"state": state, "code": "good-code"},
        headers=theirs.headers["admin"],
    )
    assert stolen.status_code == 400

    # The rightful user can, once; replay is refused.
    first = client.get(
        "/integrations/gmail/callback",
        params={"state": state, "code": "good-code"},
        headers=mine.headers["admin"],
    )
    assert first.status_code in (200, 400)
    assert callback(client, state).status_code == 400
    body = callback(client, state).text
    assert state not in body and "good-code" not in body


def test_webhook_abuse_is_rejected_without_state_changes(
    client: TestClient, two_orgs: tuple[Org, Org]
) -> None:
    mine, _ = two_orgs
    body = event_body(mine.id, plan="enterprise")
    now = time.time()
    attacks: dict[str, Any] = {
        "no signature": client.post(WEBHOOK_URL, content=body),
        "empty signature": client.post(
            WEBHOOK_URL, content=body, headers={"X-Billing-Signature": ""}
        ),
        "wrong secret": deliver(client, body, signature(body, secret="w" * 40)),
        "tampered body": deliver(
            client, body.replace(b"enterprise", b"enterpris3"), signature(body)
        ),
        "stale": deliver(client, body, signature(body, at=now - 3600)),
        "future": deliver(client, body, signature(body, at=now + 3600)),
        "wrong provider": client.post(
            "/billing/webhooks/stripe",
            content=body,
            headers={"X-Billing-Signature": signature(body)},
        ),
    }

    assert {
        name: r.status_code for name, r in attacks.items() if r.status_code not in (400, 404)
    } == {}
    plan = client.get(f"/organizations/{mine.id}/billing", headers=mine.headers["owner"]).json()[
        "plan"
    ]["key"]
    assert plan != "enterprise"


# --- 4. secret leakage ---------------------------------------------------------------------------


def server_secrets(settings: Settings) -> list[str]:
    return settings.known_secrets() + [TEST_SIGNING_KEY, TEST_WEBHOOK_SECRET]


def test_no_server_secret_appears_in_openapi_health_or_error_bodies(
    client: TestClient, api_settings: Settings, two_orgs: tuple[Org, Org]
) -> None:
    mine, theirs = two_orgs
    secrets = server_secrets(api_settings)
    bodies = [
        json.dumps(cast(FastAPI, client.app).openapi()),
        client.get("/health").text,
        client.get("/auth/me").text,  # 401
        client.get(
            f"/organizations/{theirs.id}/workflows", headers=mine.headers["owner"]
        ).text,  # 404
        client.post(
            f"/organizations/{mine.id}/integrations/gmail/connect", headers=mine.headers["viewer"]
        ).text,  # 403
        client.post("/auth/login", json={"credential": 5}).text,  # 422
        client.post("/auth/login", json={"credential": "garbage"}).text,
        client.post(WEBHOOK_URL, content=b"{", headers={"X-Billing-Signature": "t=1,v1=00"}).text,
        client.get(
            f"/organizations/{mine.id}/workflows/not-a-uuid", headers=mine.headers["owner"]
        ).text,
    ]

    joined = "\n".join(bodies)
    for secret in secrets:
        assert secret not in joined


def test_login_and_me_responses_never_contain_credentials_of_the_server_or_other_users(
    client: TestClient, two_orgs: tuple[Org, Org]
) -> None:
    mine, theirs = two_orgs
    other = login(client, "bystander@example.com")

    text = client.get("/auth/me", headers=mine.headers["owner"]).text

    assert other["refresh_token"] not in text and other["access_token"] not in text
    assert "refresh" not in text and "password" not in text.lower()


@pytest.fixture
def log_stream() -> Iterator[io.StringIO]:
    stream = io.StringIO()
    configure_logging(service="agentflow-api", level="DEBUG", stream=stream)
    yield stream
    logging.getLogger().handlers.clear()


def test_a_busy_session_never_writes_a_secret_to_the_logs(
    session: Session,
    clock: FakeClock,
    api_settings: Settings,
    build: Builder,
    log_stream: io.StringIO,
) -> None:
    from fake_google import FakeGoogle

    from app.api.dependencies import get_http_client

    google = FakeGoogle()
    app = create_app(api_settings)
    app.dependency_overrides[get_settings] = lambda: api_settings
    app.dependency_overrides[get_db_session] = lambda: session
    app.dependency_overrides[get_clock] = lambda: clock
    app.dependency_overrides[get_http_client] = lambda: google.client()
    # Re-apply the JSON handler: create_app does not touch logging outside production.
    configure_logging(
        service="agentflow-api",
        level="DEBUG",
        stream=log_stream,
        secrets=server_secrets(api_settings),
    )
    with TestClient(app) as client:
        org = make_org(client, build, "logs")
        tokens = login(client, "logger@example.com")
        _, state = start_connect(client, org, "admin")
        client.get(
            "/integrations/gmail/callback",
            params={"state": state, "code": "AUTHORIZATION-CODE-VALUE"},
            headers=org.headers["admin"],
        )
        client.get("/auth/me", headers=bearer(tokens))
        client.post("/auth/refresh", json={"refresh_token": tokens["refresh_token"]})
        client.post(
            WEBHOOK_URL,
            content=event_body(org.id),
            headers={"X-Billing-Signature": signature(event_body(org.id))},
        )
        client.get("/auth/me", headers={"Authorization": "Bearer forged.token.value"})

    logs = log_stream.getvalue()
    assert logs  # logging was active
    for secret in [
        *server_secrets(api_settings),
        tokens["access_token"],
        tokens["refresh_token"],
        state,
        "AUTHORIZATION-CODE-VALUE",
        "forged.token.value",
    ]:
        assert secret not in logs


# --- 5. rate limits against the real login ------------------------------------------------------


def test_password_guessing_against_one_account_is_throttled_even_across_addresses(
    session: Session, clock: FakeClock, api_settings: Settings
) -> None:
    settings = api_settings.model_copy(
        update={
            "rate_limit_enabled": True,
            "rate_limit_login_per_account": 3,
            "trust_forwarded_for": True,
            "auth_provider": "local",
        }
    )
    app = create_app(settings)
    app.dependency_overrides[get_settings] = lambda: settings
    app.dependency_overrides[get_db_session] = lambda: session
    app.dependency_overrides[get_clock] = lambda: clock

    with TestClient(app) as client:
        codes = [
            client.post(
                "/auth/login",
                json={"credential": f"local:victim@example.org:guess-{i}"},
                headers={"X-Forwarded-For": f"198.51.100.{i}"},
            ).status_code
            for i in range(6)
        ]

    assert codes[:3] == [401, 401, 401]
    assert codes[3:] == [429, 429, 429]
