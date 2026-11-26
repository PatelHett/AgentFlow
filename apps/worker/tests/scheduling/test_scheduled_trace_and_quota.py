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
from temporalio.client import WorkflowHandle
from sqlalchemy.orm import Session

from agentflow_execution import (
    ExecutionStatus,
    MissedPolicy,
    ScheduleDefinition,
    ScheduledRunRequest,
    connect,
    trigger_schedule,
    valid_trace_id,
)
from agentflow_llm import MockProvider
from worker.config import WorkerSettings
from worker.messages import ScheduledRunResult
from worker.postgres_store import PostgresExecutionStore
from worker.registry import NodeContext, NodeRegistry, NodeResult, default_registry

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


class Gate:
    """A node handler that holds a run in flight until the test opens it."""

    def __init__(self) -> None:
        self.entered = asyncio.Event()
        self.open = asyncio.Event()

    async def __call__(self, ctx: NodeContext) -> NodeResult:
        self.entered.set()
        await self.open.wait()
        return NodeResult(output={})


def _gated_registry(gate: Gate) -> NodeRegistry:
    registry = default_registry(MockProvider)
    registry.register("action.transform", gate)
    return registry


async def _scheduled_run_handle(world: World, definition: ScheduleDefinition) -> WorkflowHandle[Any, Any]:
    """The workflow of the (single) fire of this schedule."""
    runs = [
        w
        async for w in world.client.list_workflows(
            f'WorkflowType="ScheduledRunWorkflow" AND WorkflowId STARTS_WITH '
            f'"{definition.temporal_schedule_id}"'
        )
    ]
    [run] = runs
    return world.client.get_workflow_handle(run.id, result_type=ScheduledRunResult)


async def test_a_cancelled_child_is_reported_as_cancelled_not_failed(world: World) -> None:
    gate = Gate()
    definition = await world.schedule()
    async with world.worker(_gated_registry(gate)):
        await trigger_schedule(world.client, definition.temporal_schedule_id)
        await asyncio.wait_for(gate.entered.wait(), 30)
        [row] = world.history(definition)
        await world.client.get_workflow_handle(row["temporal_workflow_id"]).cancel()
        run = await _scheduled_run_handle(world, definition)
        result = await run.result()

    assert result.status is ExecutionStatus.CANCELLED
    assert world.history(definition)[0]["status"] == "CANCELLED"


async def test_a_terminated_scheduled_workflow_does_not_take_its_execution_down(
    world: World,
) -> None:
    gate = Gate()
    definition = await world.schedule()
    async with world.worker(_gated_registry(gate)):
        await trigger_schedule(world.client, definition.temporal_schedule_id)
        await asyncio.wait_for(gate.entered.wait(), 30)
        await (await _scheduled_run_handle(world, definition)).terminate("operator")
        gate.open.set()
        await world.wait(
            lambda: world.history(definition)[0]["status"] == "COMPLETED",
            "the orphaned execution to finish on its own",
        )


@pytest.mark.parametrize("configured", [None, 300])
async def test_the_execution_has_its_own_timeout_whatever_the_schedule_configures(
    world: World, configured: int | None
) -> None:
    gate = Gate()
    definition = await world.schedule(timeout_seconds=configured)
    async with world.worker(_gated_registry(gate)):
        await trigger_schedule(world.client, definition.temporal_schedule_id)
        await asyncio.wait_for(gate.entered.wait(), 30)
        [row] = world.history(definition)
        description = await world.client.get_workflow_handle(row["temporal_workflow_id"]).describe()
        gate.open.set()
        await world.wait(lambda: world.history(definition)[0]["status"] == "COMPLETED", "the run")

    timeout = description.raw_description.execution_config.workflow_execution_timeout
    assert timeout.ToTimedelta() >= dt.timedelta(seconds=max(configured or 0, 1))


async def test_a_run_skipped_by_a_daylight_saving_gap_is_recorded_in_the_history(
    world: World,
) -> None:
    # New York sprang forward on 2026-03-08: 02:30 local did not exist that day.
    definition = await world.schedule(
        MissedPolicy.SKIP,
        cron="30 2 * * *",
        timezone="America/New_York",
        created_at=dt.datetime(2026, 3, 1, tzinfo=dt.UTC),  # it existed on the day of the gap
    )
    await world.backfill(
        definition,
        dt.datetime(2026, 3, 7, tzinfo=dt.UTC),
        dt.datetime(2026, 3, 9, 12, tzinfo=dt.UTC),
        fires=2,  # Temporal itself fires on the 7th and the 9th only
    )

    async with world.worker():
        await world.wait(lambda: len(world.history(definition)) == 3, "three history rows")

    rows = sorted(world.history(definition), key=lambda r: r["scheduled_for"])
    assert [(r["scheduled_for"], r["error"]["type"]) for r in rows] == [
        ("2026-03-07T07:30:00Z", "MissedSchedule"),  # 02:30 EST
        ("2026-03-08T07:30:00Z", "DstSkipped"),  # 02:30 never existed; read with the old offset
        ("2026-03-09T06:30:00Z", "MissedSchedule"),  # 02:30 EDT
    ]
    skipped = rows[1]
    assert skipped["status"] == "CANCELLED"
    assert "2026-03-08 02:30" in skipped["error"]["message"]
    assert "America/New_York" in skipped["error"]["message"]
    assert world.get("/usage")["metrics"]["executions"]["used"] == 0  # none of them ran


async def test_a_backlogged_worker_still_runs_fires_within_the_configured_grace(
    world: World,
) -> None:
    # Policy skip drops late runs; "late" is measured against the schedule's grace.
    definition = await world.schedule(
        MissedPolicy.SKIP, late_grace_seconds=2 * 3600 + 1800
    )
    await world.fire_hours_ago(definition, 1, 4)  # queued 1-2 hours ago and 4-5 hours ago

    async with world.worker():
        await world.wait(
            lambda: len(world.history(definition)) == 2
            and all(r["status"] in TERMINAL for r in world.history(definition)),
            "both fires to settle",
        )

    by_age = sorted(world.history(definition), key=lambda r: r["scheduled_for"], reverse=True)
    assert [r["status"] for r in by_age] == ["COMPLETED", "CANCELLED"]
    assert by_age[1]["error"]["type"] == "MissedSchedule"


async def test_a_gap_from_before_the_schedule_existed_is_not_recorded(world: World) -> None:
    definition = await world.schedule(
        MissedPolicy.SKIP, cron="30 2 * * *", timezone="America/New_York"
    )  # created just now, long after the 2026-03-08 gap
    await world.backfill(
        definition,
        dt.datetime(2026, 3, 7, tzinfo=dt.UTC),
        dt.datetime(2026, 3, 9, 12, tzinfo=dt.UTC),
        fires=2,
    )

    async with world.worker():
        await world.wait(lambda: len(world.history(definition)) == 2, "two history rows")
        await asyncio.sleep(1)

    assert {r["error"]["type"] for r in world.history(definition)} == {"MissedSchedule"}
