"""Fixtures: a real Postgres with the real migrated schema (Alembic head).

Imported explicitly by the test modules that need them. There is deliberately no conftest.py in
the worker tests: the API tests already own a top-level ``conftest`` module name for mypy.
Requires the dev Postgres and AGENTFLOW_DATABASE_URL; a uniquely named database is created for
the test session and dropped afterwards. The API's migrations are the source of truth.
"""

import uuid
from collections.abc import Iterator

import pytest
from alembic import command
from db_support import alembic_config
from sqlalchemy import Engine, create_engine, text
from sqlalchemy.engine import URL, make_url

from worker.config import WorkerSettings
from worker.postgres_store import PostgresExecutionStore


@pytest.fixture(scope="session")
def throwaway_database() -> Iterator[URL]:
    configured = WorkerSettings().database_url
    if not configured:
        pytest.fail("AGENTFLOW_DATABASE_URL is not set; the persistence tests need Postgres.")
    base = make_url(configured)
    name = f"agentflow_worker_test_{uuid.uuid4().hex[:12]}"
    admin = create_engine(base.set(database="postgres"), isolation_level="AUTOCOMMIT")
    with admin.connect() as conn:
        conn.execute(text(f'CREATE DATABASE "{name}"'))
    try:
        yield base.set(database=name)
    finally:
        with admin.connect() as conn:
            conn.execute(text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))
        admin.dispose()


@pytest.fixture(scope="session")
def engine(throwaway_database: URL) -> Iterator[Engine]:
    command.upgrade(alembic_config(throwaway_database), "head")
    db_engine = create_engine(throwaway_database)
    yield db_engine
    db_engine.dispose()


@pytest.fixture
def store(engine: Engine) -> PostgresExecutionStore:
    return PostgresExecutionStore(engine)
