"""Seam 1: concurrent-run accounting is race-safe (ADR-017).

These tests use real, separate database connections (one per thread) on a throwaway database
with committed data, because the guarantee comes from the lock on the subscription row.
"""

import datetime as dt
import hashlib
import hmac
import json
import threading
import time
import uuid
from collections.abc import Iterator
from dataclasses import dataclass

import pytest
from alembic import command
from db_support import Builder, alembic_config
from sqlalchemy import Engine, create_engine, text
from sqlalchemy.engine import URL
from sqlalchemy.orm import Session, sessionmaker

from agentflow_execution import ExecutionRequest
from app.models.enums import Role
from app.repositories.scoped import OrgScope
from app.schemas.executions import ExecutionCreate
from app.services.billing_provider import MockBillingProvider
from app.services.billing_webhooks import WebhookService
from app.services.errors import QuotaExceededError
from app.services.executions import ExecutionService

ATTEMPTS = 8


class NullDispatcher:
    def start(self, request: ExecutionRequest) -> None:
        return None

    def cancel(self, workflow_id: str) -> bool:
        return True


@dataclass
class World:
    engine: Engine
    org: uuid.UUID
    user: uuid.UUID
    workflow: uuid.UUID

    def service(self, session: Session) -> ExecutionService:
        scope = OrgScope(self.org, self.user, Role.EDITOR)
        return ExecutionService(
            session, scope, lambda: dt.datetime.now(dt.UTC), NullDispatcher(), 3600
        )

    def count(self, status: str | None = None) -> int:
        with self.engine.connect() as conn:
            return int(
                conn.execute(
                    text(
                        "select count(*) from workflow_executions where organization_id = :o "
                        "and (cast(:s as text) is null or status = :s)"
                    ),
                    {"o": self.org, "s": status},
                ).scalar_one()
            )


@pytest.fixture
def world(fresh_database: URL) -> Iterator[World]:
    command.upgrade(alembic_config(fresh_database), "head")
    engine = create_engine(fresh_database, pool_size=ATTEMPTS + 2)
    with Session(engine) as session:
        build = Builder(session)
        org, workflow, _version = build.runnable()
        user = build.user()
        session.commit()
    yield World(engine, org, user, workflow)
    engine.dispose()


def race(world: World, attempts: int = ATTEMPTS) -> list[BaseException | None]:
    """Start ``attempts`` runs at the same instant, each on its own connection."""
    factory = sessionmaker(world.engine)
    barrier = threading.Barrier(attempts)
    outcomes: list[BaseException | None] = [None] * attempts

    def attempt(index: int) -> None:
        with factory() as session:
            service = world.service(session)
            barrier.wait()
            try:
                service.start(ExecutionCreate(workflow_id=world.workflow))
            except BaseException as exc:  # noqa: BLE001 - the outcome is the test's data
                outcomes[index] = exc

    threads = [threading.Thread(target=attempt, args=(i,)) for i in range(attempts)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=30)
    return outcomes


def refused(outcomes: list[BaseException | None]) -> list[QuotaExceededError]:
    errors = [o for o in outcomes if o is not None]
    assert all(isinstance(e, QuotaExceededError) for e in errors), errors
    return [e for e in errors if isinstance(e, QuotaExceededError)]


def test_simultaneous_starts_never_exceed_the_concurrent_run_limit(world: World) -> None:
    outcomes = race(world)

    rejected = refused(outcomes)
    assert outcomes.count(None) == 2  # the free plan allows two concurrent runs
    assert {e.resource for e in rejected} == {"concurrent_executions"}
    assert world.count("PENDING") == 2


def test_simultaneous_starts_never_exceed_the_monthly_limit(world: World) -> None:
    with Session(world.engine) as session:
        build = Builder(session)
        version = build.version(world.org, world.workflow, number=2)
        session.execute(
            text(
                "insert into workflow_executions (organization_id, workflow_id, "
                " workflow_version_id, trigger_type, temporal_workflow_id, status) "
                "select :o, :w, :v, 'manual', 'seed-' || gen_random_uuid()::text, 'COMPLETED' "
                "from generate_series(1, 99)"
            ),
            {"o": world.org, "w": world.workflow, "v": version},
        )
        session.commit()

    outcomes = race(world)

    assert outcomes.count(None) == 1  # 99 used of 100: exactly one more run fits
    assert {e.resource for e in refused(outcomes)} == {"executions"}
    assert world.count() == 100


def test_simultaneous_duplicate_webhook_deliveries_are_applied_once(world: World) -> None:
    secret = "race-secret"
    provider = MockBillingProvider(secret, 300)
    body = json.dumps(
        {
            "id": "evt_race",
            "type": "subscription.updated",
            "organization_id": str(world.org),
            "created": int(time.time()),
            "data": {"plan": "pro"},
        }
    ).encode()
    timestamp = int(time.time())
    mac = hmac.new(secret.encode(), f"{timestamp}.".encode() + body, hashlib.sha256)
    header = f"t={timestamp},v1={mac.hexdigest()}"
    factory = sessionmaker(world.engine)
    barrier = threading.Barrier(ATTEMPTS)
    results: list[str] = []

    def deliver() -> None:
        with factory() as session:
            service = WebhookService(session, provider, lambda: dt.datetime.now(dt.UTC))
            barrier.wait()
            results.append(service.handle(body, header))

    threads = [threading.Thread(target=deliver) for _ in range(ATTEMPTS)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=30)

    assert sorted(results) == ["duplicate"] * (ATTEMPTS - 1) + ["processed"]
    with world.engine.connect() as conn:
        recorded = conn.execute(text("select count(*) from billing_webhook_events")).scalar_one()
        plan = conn.execute(text("select plan_key from organization_subscriptions")).scalar_one()
    assert (recorded, plan) == (1, "pro")
