"""Fixtures that run the real Alembic migration on a throwaway Postgres database.

Requires the dev Postgres (`make up` or `docker compose ... up -d postgres`) and
AGENTFLOW_DATABASE_URL (from .env). A uniquely named database is created per test session and
dropped afterwards. Each test runs inside a transaction that is rolled back.
"""

import uuid
from collections.abc import Iterator
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from billing_helpers import acme, billing_dispatcher, real_time_clock  # noqa: F401
from cryptography.fernet import Fernet
from db_support import TEST_SIGNING_KEY, TEST_WEBHOOK_SECRET, Builder, FakeClock, alembic_config
from fake_google import FakeGoogle
from fastapi import FastAPI
from fastapi.testclient import TestClient
from integration_helpers import Org, make_org
from pydantic import SecretStr
from sqlalchemy import Engine, create_engine, text
from sqlalchemy.engine import URL, make_url
from sqlalchemy.orm import Session
from webhook_helpers import hook_dispatcher, hooks  # noqa: F401

from agentflow_llm import FactoryProviderResolver, MockProvider
from app.api.agents import get_provider_resolver
from app.api.dependencies import get_clock, get_db_session, get_http_client, get_settings
from app.core.config import Settings
from app.main import create_app

API_ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture(scope="session")
def base_url() -> URL:
    database_url = Settings().database_url
    if not database_url:
        pytest.fail(
            "AGENTFLOW_DATABASE_URL is not set; copy .env.example to .env and run `make up`."
        )
    return make_url(database_url)


@pytest.fixture(scope="session")
def throwaway_database(base_url: URL) -> Iterator[URL]:
    name = f"agentflow_test_{uuid.uuid4().hex[:12]}"
    admin = create_engine(base_url.set(database="postgres"), isolation_level="AUTOCOMMIT")
    try:
        with admin.connect() as conn:
            conn.execute(text(f'CREATE DATABASE "{name}"'))
    except Exception as exc:  # noqa: BLE001
        pytest.fail(f"Cannot reach Postgres at {base_url.host}:{base_url.port}: {exc}")
    try:
        yield base_url.set(database=name)
    finally:
        with admin.connect() as conn:
            conn.execute(text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))
        admin.dispose()


@pytest.fixture
def fresh_database(base_url: URL) -> Iterator[URL]:
    """An empty, uniquely named database for tests that must control the migration state."""
    name = f"agentflow_test_{uuid.uuid4().hex[:12]}"
    admin = create_engine(base_url.set(database="postgres"), isolation_level="AUTOCOMMIT")
    with admin.connect() as conn:
        conn.execute(text(f'CREATE DATABASE "{name}"'))
    try:
        yield base_url.set(database=name)
    finally:
        with admin.connect() as conn:
            conn.execute(text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))
        admin.dispose()


@pytest.fixture(scope="session")
def alembic_cfg(throwaway_database: URL) -> Config:
    return alembic_config(throwaway_database)


@pytest.fixture(scope="session")
def migrated_engine(throwaway_database: URL, alembic_cfg: Config) -> Iterator[Engine]:
    command.upgrade(alembic_cfg, "head")
    engine = create_engine(throwaway_database)
    yield engine
    engine.dispose()


@pytest.fixture
def session(migrated_engine: Engine) -> Iterator[Session]:
    connection = migrated_engine.connect()
    outer = connection.begin()
    db_session = Session(bind=connection, join_transaction_mode="create_savepoint")
    try:
        yield db_session
    finally:
        db_session.close()
        outer.rollback()
        connection.close()


@pytest.fixture
def build(session: Session) -> Builder:
    return Builder(session)


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock()


@pytest.fixture
def api_settings(throwaway_database: URL) -> Settings:
    return Settings(
        _env_file=None,
        environment="test",
        # Routes that open their own sessions (SSE) must reach the throwaway test database
        # without depending on AGENTFLOW_DATABASE_URL being exported in the caller's shell.
        database_url=throwaway_database.render_as_string(hide_password=False),
        auth_signing_key=SecretStr(TEST_SIGNING_KEY),
        billing_webhook_secret=SecretStr(TEST_WEBHOOK_SECRET),
        encryption_keys=SecretStr(f"test-key:{Fernet.generate_key().decode()}"),
        google_client_id="test-client-id.apps.googleusercontent.com",
        google_client_secret=SecretStr("test-client-secret"),
    )


@pytest.fixture
def google() -> FakeGoogle:
    """Fake Google OAuth + Gmail; no test ever reaches the network."""
    return FakeGoogle()


@pytest.fixture
def client(
    session: Session, clock: FakeClock, api_settings: Settings, google: FakeGoogle
) -> Iterator[TestClient]:
    """The real FastAPI app on the migrated test database, with a controllable clock."""
    app = create_app()
    app.dependency_overrides[get_settings] = lambda: api_settings
    app.dependency_overrides[get_db_session] = lambda: session
    app.dependency_overrides[get_clock] = lambda: clock
    app.dependency_overrides[get_http_client] = lambda: google.client()
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture
def build_org(client: TestClient, build: Builder) -> Org:
    """An organization with one logged-in user per role (for the ADR-013 tests)."""
    return make_org(client, build, "a")


@pytest.fixture
def agent_resolver(client: TestClient) -> Iterator[None]:
    """Agents resolve their model through ADR-023's resolver: here every model of the one provider
    exists and supports everything (no organization settings, no real key, no network)."""
    app: FastAPI = client.app  # type: ignore[assignment]
    app.dependency_overrides[get_provider_resolver] = lambda: FactoryProviderResolver(
        lambda: MockProvider()
    )
    yield
    del app.dependency_overrides[get_provider_resolver]
