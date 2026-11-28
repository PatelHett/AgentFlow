"""Rate limiting: a sliding-window limiter and the routes it protects, with real requests."""

import uuid

import pytest
from fastapi.testclient import TestClient

from app.api.dependencies import get_settings
from app.core.config import Settings
from app.core.rate_limit import RateLimiter
from app.main import create_app

ORG = uuid.uuid4()


class FakeClock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def no_database(settings: Settings) -> TestClient:
    """The app with these settings and no database: protected routes answer 503, not 5xx noise."""
    app = create_app(settings)
    app.dependency_overrides[get_settings] = lambda: settings
    return TestClient(app)


def make_client(**overrides: object) -> TestClient:
    settings = Settings(_env_file=None, database_url=None, rate_limit_enabled=True, **overrides)  # type: ignore[arg-type]
    return no_database(settings)


# --- the limiter itself ------------------------------------------------------------------------


def test_the_limiter_allows_up_to_the_limit_then_reports_when_to_retry() -> None:
    clock = FakeClock()
    limiter = RateLimiter(clock=clock)

    assert [limiter.hit("k", limit=3, window=60) for _ in range(3)] == [None, None, None]
    retry_after = limiter.hit("k", limit=3, window=60)

    assert retry_after is not None and 1 <= retry_after <= 60


def test_the_window_slides_so_capacity_returns_after_the_oldest_hit_expires() -> None:
    clock = FakeClock()
    limiter = RateLimiter(clock=clock)
    for _ in range(3):
        limiter.hit("k", limit=3, window=60)
        clock.now += 10

    assert limiter.hit("k", limit=3, window=60) is not None
    clock.now += 31  # the first hit (t=1000) is now 61s old
    assert limiter.hit("k", limit=3, window=60) is None


def test_keys_are_independent() -> None:
    limiter = RateLimiter(clock=FakeClock())
    limiter.hit("a", limit=1, window=60)

    assert limiter.hit("a", limit=1, window=60) is not None
    assert limiter.hit("b", limit=1, window=60) is None


def test_rejected_hits_do_not_extend_the_block() -> None:
    clock = FakeClock()
    limiter = RateLimiter(clock=clock)
    limiter.hit("k", limit=1, window=60)
    for _ in range(50):
        clock.now += 1
        limiter.hit("k", limit=1, window=60)  # rejected, must not be recorded

    clock.now = 1061
    assert limiter.hit("k", limit=1, window=60) is None


def test_memory_is_bounded_by_pruning_idle_keys() -> None:
    clock = FakeClock()
    limiter = RateLimiter(clock=clock, max_keys=100)
    for i in range(500):
        limiter.hit(f"ip-{i}", limit=5, window=60)
        clock.now += 1

    assert limiter.tracked_keys() <= 100


# --- the protected routes ----------------------------------------------------------------------

LOGIN = {"credential": "dev:a@example.org"}

ROUTES = [
    ("login", "post", "/auth/login", {"json": LOGIN}, "rate_limit_login"),
    ("refresh", "post", "/auth/refresh", {"json": {"refresh_token": "x"}}, "rate_limit_refresh"),
    ("webhook", "post", "/billing/webhooks/mock", {"content": b"{}"}, "rate_limit_webhook"),
    (
        "callback",
        "get",
        "/integrations/gmail/callback?state=abc",
        {},
        "rate_limit_oauth_callback",
    ),
    (
        "generation",
        "post",
        f"/organizations/{ORG}/workflows/generate",
        {"json": {"description": "x"}},
        "rate_limit_generation",
    ),
    (
        "generation_suggest_config",  # ADR-034 field fill shares the generation bucket
        "post",
        f"/organizations/{ORG}/workflows/suggest-config",
        {"json": {}},
        "rate_limit_generation",
    ),
    (
        "execution_start",
        "post",
        f"/organizations/{ORG}/executions",
        {"json": {}},
        "rate_limit_execution_start",
    ),
]


@pytest.mark.parametrize(("name", "method", "path", "kwargs", "setting"), ROUTES)
def test_each_protected_route_answers_429_with_retry_after_once_over_its_limit(
    name: str, method: str, path: str, kwargs: dict[str, object], setting: str
) -> None:
    client = make_client(**{setting: 3})

    statuses = [getattr(client, method)(path, **kwargs).status_code for _ in range(3)]
    assert 429 not in statuses, name
    blocked = getattr(client, method)(path, **kwargs)

    assert blocked.status_code == 429
    assert blocked.headers["retry-after"].isdigit() and int(blocked.headers["retry-after"]) >= 1
    assert blocked.json() == {"detail": "rate limit exceeded"}


def test_the_response_never_reveals_which_limiter_fired() -> None:
    client = make_client(rate_limit_login=1, rate_limit_webhook=1)
    client.post("/auth/login", json=LOGIN)
    client.post("/billing/webhooks/mock", content=b"{}")

    a = client.post("/auth/login", json=LOGIN)
    b = client.post("/billing/webhooks/mock", content=b"{}")

    assert a.status_code == b.status_code == 429
    assert a.content == b.content
    varying = {"retry-after", "x-trace-id"}
    assert {k: v for k, v in a.headers.items() if k not in varying} == {
        k: v for k, v in b.headers.items() if k not in varying
    }


def test_limits_are_per_client_address_and_do_not_trust_forwarded_headers_by_default() -> None:
    client = make_client(rate_limit_login=1)
    client.post("/auth/login", json=LOGIN)

    spoofed = client.post("/auth/login", json=LOGIN, headers={"X-Forwarded-For": "203.0.113.9"})

    assert spoofed.status_code == 429  # a spoofed header cannot buy a fresh budget


def test_behind_the_trusted_proxy_each_forwarded_client_has_its_own_budget() -> None:
    client = make_client(rate_limit_login=1, trust_forwarded_for=True)

    def login_as(ip: str) -> int:
        return client.post("/auth/login", json=LOGIN, headers={"X-Forwarded-For": ip}).status_code

    assert login_as("198.51.100.1") != 429
    assert login_as("198.51.100.1") == 429
    assert login_as("198.51.100.2") != 429
    # Only the rightmost entry (appended by our proxy) counts: a client-supplied prefix is ignored.
    assert login_as("1.1.1.1, 198.51.100.1") == 429


def test_one_account_cannot_be_hammered_from_many_addresses() -> None:
    client = make_client(
        rate_limit_login=100, rate_limit_login_per_account=3, trust_forwarded_for=True
    )
    codes = [
        client.post(
            "/auth/login",
            json={"credential": "local:victim@example.org:guess-" + str(i)},
            headers={"X-Forwarded-For": f"198.51.100.{i}"},
        ).status_code
        for i in range(5)
    ]

    assert codes[:3] != [429] * 3
    assert codes[3:] == [429, 429]


def test_rate_limiting_is_off_by_default_outside_production() -> None:
    client = no_database(Settings(_env_file=None, database_url=None))

    codes = {client.post("/auth/login", json=LOGIN).status_code for _ in range(30)}

    assert 429 not in codes


def test_rate_limiting_is_on_by_default_in_production() -> None:
    settings = Settings(
        _env_file=None,
        environment="production",
        auth_signing_key="q7Zr2mXv9LkT4bYw1NcHs8DjFgP3aUeR6oIt0VxEyB5",
        database_url="postgresql+psycopg://a:q7Zr2mXv9LkT4bYw1NcHs8DjFgP3aUeR6oIt0VxEyB5@db/x",
        auth_provider="local",
        local_users="a@example.org:x",
    )

    assert settings.rate_limits_active is True
