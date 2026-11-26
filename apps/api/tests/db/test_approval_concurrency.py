"""Seam 2 (ADR-014): two people deciding the same request at the same instant.

Real, separate database connections (one per thread) on a throwaway database with committed data,
because the guarantee comes from the row lock taken by the decision (the first decision wins, every
other one is the 409 ``approval_already_decided``).
"""

import datetime as dt
import threading
import uuid
from collections.abc import Iterator
from dataclasses import dataclass, field

import pytest
from alembic import command
from db_support import Builder, alembic_config
from sqlalchemy import Engine, create_engine, text
from sqlalchemy.engine import URL
from sqlalchemy.orm import Session, sessionmaker

from agentflow_execution import SignalMessage
from app.models.enums import Role
from app.repositories.scoped import OrgScope
from app.services.approvals import ApprovalService
from app.services.errors import ApprovalConflictError

CONTENDERS = 6


@dataclass
class Recorder:
    signals: list[tuple[str, SignalMessage]] = field(default_factory=list)

    def signal(self, workflow_id: str, message: SignalMessage) -> None:
        self.signals.append((workflow_id, message))


@dataclass
class World:
    engine: Engine
    org: uuid.UUID
    request: uuid.UUID
    approvers: list[uuid.UUID]


@pytest.fixture
def world(fresh_database: URL) -> Iterator[World]:
    command.upgrade(alembic_config(fresh_database), "head")
    engine = create_engine(fresh_database, pool_size=CONTENDERS + 2)
    with Session(engine) as session:
        build = Builder(session)
        org, workflow, version = build.runnable()
        execution = build.execution(
            org, workflow, version, status="WAITING_APPROVAL", temporal_workflow_id="wf-race"
        )
        approvers = [build.user() for _ in range(CONTENDERS)]
        request = session.execute(
            text(
                "insert into approval_requests (organization_id, execution_id, node_id, "
                "requested_action, expires_at) values (:o, :e, 'ask', "
                "cast('{\"kind\": \"gate\"}' as jsonb), clock_timestamp() + interval '1 hour') "
                "returning id"
            ),
            {"o": org, "e": execution},
        ).scalar_one()
        session.commit()
    yield World(engine, org, request, approvers)
    engine.dispose()


def test_exactly_one_of_several_simultaneous_decisions_wins_and_the_rest_get_a_conflict(
    world: World,
) -> None:
    factory = sessionmaker(world.engine)
    recorder = Recorder()
    barrier = threading.Barrier(CONTENDERS)
    outcomes: list[object] = [None] * CONTENDERS

    def decide(index: int) -> None:
        with factory() as session:
            service = ApprovalService(
                session,
                OrgScope(world.org, world.approvers[index], Role.ADMIN),
                lambda: dt.datetime.now(dt.UTC),
                recorder,
            )
            barrier.wait()
            try:
                if index % 2:
                    outcomes[index] = service.reject(world.request, None)
                else:
                    outcomes[index] = service.approve(world.request, None)
            except BaseException as exc:  # noqa: BLE001 - the outcome is the test's data
                outcomes[index] = exc

    threads = [threading.Thread(target=decide, args=(i,)) for i in range(CONTENDERS)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=30)

    winners = [i for i, o in enumerate(outcomes) if not isinstance(o, BaseException)]
    losers = [o for o in outcomes if isinstance(o, BaseException)]
    assert len(winners) == 1, outcomes
    assert len(losers) == CONTENDERS - 1
    assert all(
        isinstance(e, ApprovalConflictError) and e.code == "approval_already_decided"
        for e in losers
    ), losers
    with world.engine.connect() as conn:
        row = conn.execute(
            text("select status, decided_by_id from approval_requests where id = :i"),
            {"i": world.request},
        ).one()
        audited = conn.execute(
            text("select count(*) from audit_logs where resource_id = :i"), {"i": world.request}
        ).scalar_one()
    assert row.decided_by_id == world.approvers[winners[0]]  # the winner's decision stands
    assert row.status == ("rejected" if winners[0] % 2 else "approved")
    assert audited == 1
    assert len(recorder.signals) == 1  # the workflow is woken once
