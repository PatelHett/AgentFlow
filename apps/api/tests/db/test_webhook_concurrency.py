"""ADR-028 acceptance: the replay claim is atomic (real parallel connections, as in ADR-017).

Each thread has its own database connection on a throwaway database with committed data, because
the guarantee comes from the unique constraint, not from anything in the process.
"""

import datetime as dt
import threading
import uuid
from collections.abc import Iterator
from dataclasses import dataclass

import pytest
from alembic import command
from cryptography.fernet import Fernet
from db_support import Builder, alembic_config
from sqlalchemy import Engine, create_engine, text
from sqlalchemy.engine import URL
from sqlalchemy.orm import Session, sessionmaker
from webhook_helpers import RecordingDispatcher, add_workflow

from agentflow_integrations import CredentialCipher
from app.models.enums import Role
from app.repositories.scoped import OrgScope
from app.schemas.webhooks import WebhookCreate
from app.services.webhook_delivery import DeliveryRefused, WebhookDeliveryService
from app.services.webhook_signing import compute_signature
from app.services.webhooks import WebhookManagementService

ATTEMPTS = 8
BODY = b'{"order_id":"A-1001"}'


@dataclass
class World:
    engine: Engine
    public_id: str
    secret: str
    cipher: CredentialCipher
    org: uuid.UUID

    def executions(self) -> int:
        with self.engine.connect() as conn:
            return int(conn.execute(text("select count(*) from workflow_executions")).scalar_one())


@pytest.fixture
def world(fresh_database: URL) -> Iterator[World]:
    command.upgrade(alembic_config(fresh_database), "head")
    engine = create_engine(fresh_database, pool_size=ATTEMPTS + 2)
    cipher = CredentialCipher.from_setting(f"race-key:{Fernet.generate_key().decode()}")
    clock = lambda: dt.datetime.now(dt.UTC)  # noqa: E731
    with Session(engine) as session:
        build = Builder(session)
        org = build.org()
        admin = build.user()
        workflow, _version = add_workflow(build, org)
        session.commit()
        created = WebhookManagementService(
            session, OrgScope(org, admin, Role.ADMIN), clock, cipher, "http://test"
        ).create(WebhookCreate(workflow_id=workflow, name="race"))
    yield World(engine, created.public_id, created.secret, cipher, org)
    engine.dispose()


def race(world: World) -> list[object]:
    """Eight identical signed requests, released at the same instant after authentication."""
    factory = sessionmaker(world.engine)
    now = dt.datetime.now(dt.UTC)
    timestamp = str(int(now.timestamp()))
    signature = compute_signature(world.secret, timestamp, BODY)
    barrier = threading.Barrier(ATTEMPTS)
    outcomes: list[object] = [None] * ATTEMPTS

    def attempt(index: int) -> None:
        with factory() as session:
            service = WebhookDeliveryService(
                session, lambda: dt.datetime.now(dt.UTC), world.cipher, RecordingDispatcher(), 3600
            )
            try:
                webhook = service.resolve(world.public_id)
                service.authenticate(
                    webhook, timestamp_header=timestamp, signature_header=signature, body=BODY
                )
                barrier.wait(timeout=30)  # every request has passed the read-only replay check
                outcomes[index] = service.accept(
                    webhook,
                    payload={"order_id": "A-1001"},
                    body=BODY,
                    timestamp_header=timestamp,
                    signature_header=signature,
                    idempotency_key=None,
                    trace_id="0" * 32,
                )
            except BaseException as exc:  # noqa: BLE001 - the outcome is the test's data
                outcomes[index] = exc
                barrier.abort()

    threads = [threading.Thread(target=attempt, args=(i,)) for i in range(ATTEMPTS)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=60)
    return outcomes


def test_eight_concurrent_identical_requests_produce_one_execution_and_seven_401s(
    world: World,
) -> None:
    outcomes = race(world)

    refused = [o for o in outcomes if isinstance(o, DeliveryRefused)]
    accepted = [o for o in outcomes if not isinstance(o, BaseException)]
    assert len(accepted) == 1, outcomes
    assert len(refused) == ATTEMPTS - 1, outcomes
    assert {r.status for r in refused} == {401}
    assert world.executions() == 1


def test_without_the_unique_constraint_the_same_race_runs_the_request_more_than_once(
    world: World,
) -> None:
    """Proof that the constraint, and nothing else, makes the claim atomic."""
    with world.engine.begin() as conn:
        conn.execute(
            text(
                "alter table webhook_deliveries "
                "drop constraint uq_webhook_deliveries_webhook_id_replay_key"
            )
        )

    race(world)

    assert world.executions() > 1
