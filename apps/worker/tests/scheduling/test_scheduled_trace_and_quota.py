"""Scheduled fires through the scheduled-run workflow, observed through the API (ADR-015/017).

Real Temporal and Postgres; the worker records and runs each fire, the API shows the result:
schedule history, execution events and the usage numbers.
"""

import asyncio
import datetime as dt
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from collections.abc import AsyncIterator, Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient
from pg_fixtures import engine, store, throwaway_database  # noqa: F401
from scheduled_support import TERMINAL, World, make_api
from sqlalchemy import Engine, text
from sqlalchemy.orm import Session

from agentflow_execution import (
    MissedPolicy,
    ScheduleDefinition,
    ScheduledRunRequest,
    connect,
    trigger_schedule,
    valid_trace_id,
)
from worker.config import WorkerSettings
from worker.postgres_store import PostgresExecutionStore

pytestmark = pytest.mark.anyio


@pytest.fixture
def api(engine: Engine) -> Iterator[TestClient]:  # noqa: F811
    yield from make_api(engine)


@pytest.fixture
async def world(engine: Engine, api: TestClient) -> AsyncIterator[World]:  # noqa: F811
    settings = WorkerSettings()
    w = World(await connect(settings.temporal_address, settings.temporal_namespace), engine, api)
    yield w
    await w.cleanup()


async def test_every_scheduled_fire_has_its_own_trace_id_in_history_and_events(
    world: World,
) -> None:
    definition = await world.schedule()
    async with world.worker():
        await trigger_schedule(world.client, definition.temporal_schedule_id)
        await world.wait(lambda: len(world.history(definition)) == 1, "the first fire")
        await asyncio.sleep(1.5)  # a fire's workflow id carries its time to the second
        await trigger_schedule(world.client, definition.temporal_schedule_id)
        await world.wait(
            lambda: [r["status"] for r in world.history(definition)] == ["COMPLETED"] * 2,
            "two completed fires",
        )

    first, second = world.history(definition)
    assert valid_trace_id(first["trace_id"])
    assert valid_trace_id(second["trace_id"])
    assert first["trace_id"] != second["trace_id"]
    events = world.get(f"/executions/{first['id']}/logs?limit=100")["items"]
    assert events
    assert {e["trace_id"] for e in events} == {first["trace_id"]}


async def _fire_once(world: World, definition: ScheduleDefinition) -> dict[str, Any]:
    async with world.worker():
        await trigger_schedule(world.client, definition.temporal_schedule_id)
        await world.wait(
            lambda: len(world.history(definition)) == 1
            and world.history(definition)[0]["status"] in TERMINAL,
            "the fire to settle",
        )
    [row] = world.history(definition)
    return row


async def test_a_fire_over_the_monthly_run_limit_is_refused_visibly_and_uncounted(
    world: World,
) -> None:
    world.seed_executions(100)  # the free plan's allowance
    definition = await world.schedule()

    row = await _fire_once(world, definition)

    assert row["status"] == "CANCELLED"
    assert row["error"]["type"] == "QuotaExceeded"
    assert "executions" in row["error"]["message"]
    assert row["steps"] == []
    assert row["trace_id"]
    usage = world.get("/usage")["metrics"]["executions"]
    assert usage["used"] == 100  # the refused fire did not use up anything


async def test_a_fire_at_the_concurrent_run_limit_is_refused(world: World) -> None:
    world.seed_executions(2, status="RUNNING")  # the free plan's concurrent allowance
    definition = await world.schedule()

    row = await _fire_once(world, definition)

    assert row["status"] == "CANCELLED"
    assert row["error"]["type"] == "QuotaExceeded"
    assert "concurrent" in row["error"]["message"]


async def test_a_fire_over_the_token_budget_is_refused(world: World) -> None:
    world.seed_tokens(100_000)  # the free plan's monthly budget
    definition = await world.schedule()

    row = await _fire_once(world, definition)

    assert row["status"] == "CANCELLED"
    assert row["error"]["type"] == "QuotaExceeded"
    assert "tokens" in row["error"]["message"]


async def test_simultaneous_fires_cannot_overshoot_the_plan(world: World) -> None:
    world.seed_executions(98)  # room for exactly two more this month
    definition = await world.schedule(MissedPolicy.CATCH_UP)
    await world.fire_missed(definition, 6)  # six fires queued while no worker polls

    async with world.worker():
        await world.wait(
            lambda: len(world.history(definition)) == 6
            and all(r["status"] in TERMINAL for r in world.history(definition)),
            "six settled fires",
        )

    statuses = sorted(r["status"] for r in world.history(definition))
    assert statuses == ["CANCELLED"] * 4 + ["COMPLETED"] * 2
    assert world.get("/usage")["metrics"]["executions"]["used"] == 100


def _seed_schedule(engine: Engine) -> tuple[uuid.UUID, uuid.UUID, uuid.UUID]:  # noqa: F811
    with Session(engine) as session:
        org = session.execute(
            text("insert into organizations (name, slug) values (:s, :s) returning id"),
            {"s": f"org-{uuid.uuid4().hex[:12]}"},
        ).scalar_one()
        project = session.execute(
            text("insert into projects (organization_id, name) values (:o, 'p') returning id"),
            {"o": org},
        ).scalar_one()
        workflow = session.execute(
            text(
                "insert into workflows (organization_id, project_id, name) "
                "values (:o, :p, 'w') returning id"
            ),
            {"o": org, "p": project},
        ).scalar_one()
        session.execute(
            text(
                "insert into workflow_versions (organization_id, workflow_id, version_number, "
                "definition) values (:o, :w, 1, '{}'::jsonb)"
            ),
            {"o": org, "w": workflow},
        )
        schedule = session.execute(
            text(
                "insert into workflow_schedules (organization_id, workflow_id, name, cron, "
                "timezone, enabled, temporal_schedule_id) "
                "values (:o, :w, 'race', '* * * * *', 'UTC', false, :t) returning id"
            ),
            {"o": org, "w": workflow, "t": f"race-{uuid.uuid4()}"},
        ).scalar_one()
        session.commit()
    return org, workflow, schedule


def test_threads_recording_fires_at_the_same_instant_take_exactly_the_free_slots(
    engine: Engine,  # noqa: F811
) -> None:
    """The subscription-row lock, with real parallel connections (as the billing race tests)."""
    org, workflow, schedule = _seed_schedule(engine)
    store = PostgresExecutionStore(engine)
    request = ScheduledRunRequest(
        organization_id=org,
        workflow_id=workflow,
        schedule_id=schedule,
        cron="* * * * *",
        timezone="UTC",
    )
    now = dt.datetime.now(dt.UTC)
    barrier = threading.Barrier(8)

    def fire(_: int) -> str:
        barrier.wait()
        recorded = store.record_scheduled_execution(request, uuid.uuid4(), now, now, None, "t")
        return recorded.status.value

    with ThreadPoolExecutor(max_workers=8) as pool:
        statuses = list(pool.map(fire, range(8)))

    assert sorted(statuses) == ["CANCELLED"] * 6 + ["PENDING"] * 2  # the free plan allows 2 at once
