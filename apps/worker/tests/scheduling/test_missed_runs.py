"""Seam 3: scheduled fires, missed-schedule policies and recovery after worker downtime.

Real Temporal (unique task queue and schedule ids, everything deleted afterwards), real Postgres
with the migrated schema, and an in-process worker. "Downtime" is the time during which no worker
polls the task queue: the schedule fires and the runs wait in Temporal, and when the worker
comes back the policy decides which of them still execute.

Past fires are produced with Temporal's backfill at exact hour marks (cron ``0 * * * *``), so the
lag of each run is known: the run due at hour mark ``H - n`` is at least ``n`` hours late.
"""

import asyncio
import datetime as dt
import json
import uuid
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass

import pytest
from execution_support import linear, node
from pg_fixtures import engine, store, throwaway_database  # noqa: F401
from sqlalchemy import Engine, text
from sqlalchemy.orm import Session
from temporalio.client import Client

from agentflow_execution import (
    MissedPolicy,
    ScheduleDefinition,
    backfill_schedule,
    connect,
    create_schedule,
    delete_schedule,
    describe_schedule,
    trigger_schedule,
)
from agentflow_llm import MockProvider
from worker.config import WorkerSettings
from worker.postgres_store import PostgresExecutionStore
from worker.registry import default_registry
from worker.runtime import build_worker

pytestmark = pytest.mark.anyio

HOUR = dt.timedelta(hours=1)
TERMINAL = ("COMPLETED", "FAILED", "CANCELLED")


@dataclass(frozen=True)
class Row:
    status: str
    trigger_type: str
    scheduled_for: dt.datetime | None
    error_type: str | None


class Env:
    def __init__(self, client: Client, engine: Engine) -> None:
        self.client = client
        self.engine = engine
        self.task_queue = f"adr015-missed-{uuid.uuid4().hex}"
        self.created: list[str] = []
        self.org, self.workflow, self.version = self._seed_workflow()
        self.hour = dt.datetime.now(dt.UTC).replace(minute=0, second=0, microsecond=0)

    def _seed_workflow(self) -> tuple[uuid.UUID, uuid.UUID, uuid.UUID]:
        definition = linear(node("double", "action.transform", {"expression": "1 + 1"}))
        with Session(self.engine) as session:
            org = session.execute(
                text("insert into organizations (name, slug) values (:s, :s) returning id"),
                {"s": f"org-{uuid.uuid4().hex[:12]}"},
            ).scalar_one()
            # These tests are about missed-run policies, not quotas: a plan with room for a burst
            # of recovered runs (the free plan's two concurrent runs would refuse the third).
            session.execute(
                text(
                    "insert into organization_subscriptions (organization_id, plan_key) "
                    "values (:o, 'pro')"
                ),
                {"o": org},
            )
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
            version = session.execute(
                text(
                    "insert into workflow_versions "
                    "(organization_id, workflow_id, version_number, definition) "
                    "values (:o, :w, 1, cast(:d as jsonb)) returning id"
                ),
                {"o": org, "w": workflow, "d": json.dumps(definition)},
            ).scalar_one()
            session.commit()
        return org, workflow, version

    async def schedule(
        self,
        policy: MissedPolicy,
        *,
        window_seconds: int = 24 * 3600,
        cron: str = "0 * * * *",
    ) -> ScheduleDefinition:
        schedule_id = uuid.uuid4()
        definition = ScheduleDefinition(
            organization_id=self.org,
            workflow_id=self.workflow,
            schedule_id=schedule_id,
            name="missed",
            cron=cron,
            timezone="UTC",
            enabled=False,  # fires come from backfill/trigger, never from the clock
            missed_policy=policy,
            catchup_window_seconds=window_seconds,
            late_grace_seconds=5,
        )
        with Session(self.engine) as session:
            session.execute(
                text(
                    "insert into workflow_schedules (id, organization_id, workflow_id, name, cron, "
                    "timezone, enabled, missed_policy, catchup_window_seconds, "
                    "temporal_schedule_id)"
                    " values (:i, :o, :w, 'missed', :c, 'UTC', false, :p, :cw, :t)"
                ),
                {
                    "i": schedule_id,
                    "o": self.org,
                    "w": self.workflow,
                    "c": cron,
                    "p": policy.value,
                    "cw": window_seconds,
                    "t": definition.temporal_schedule_id,
                },
            )
            session.commit()
        self.created.append(definition.temporal_schedule_id)
        await create_schedule(self.client, definition, task_queue=self.task_queue)
        return definition

    async def fire_missed(self, definition: ScheduleDefinition, *hours_ago: int) -> None:
        """Temporal starts the runs due at hour mark (H - n) now, with no worker to run them."""
        for n in hours_ago:
            due = self.hour - n * HOUR
            end = min(due + dt.timedelta(seconds=30), dt.datetime.now(dt.UTC))
            await backfill_schedule(
                self.client,
                definition.temporal_schedule_id,
                start=due - dt.timedelta(seconds=30),
                end=end,
            )
        deadline = asyncio.get_running_loop().time() + 40
        while (
            await describe_schedule(self.client, definition.temporal_schedule_id)
        ).action_count < len(hours_ago):
            if asyncio.get_running_loop().time() > deadline:
                raise TimeoutError("the schedule did not start its runs")
            await asyncio.sleep(0.2)

    async def _wait(self, condition: Callable[[], bool], what: str, timeout: float = 40) -> None:
        deadline = asyncio.get_running_loop().time() + timeout
        while not condition():
            if asyncio.get_running_loop().time() > deadline:
                raise TimeoutError(f"timed out waiting for {what}")
            await asyncio.sleep(0.2)

    def rows(self, definition: ScheduleDefinition) -> list[Row]:
        with self.engine.connect() as conn:
            found = conn.execute(
                text(
                    "select status, trigger_type, scheduled_for, error->>'type' "
                    "from workflow_executions where schedule_id = :s order by scheduled_for"
                ),
                {"s": definition.schedule_id},
            ).all()
        return [Row(*r) for r in found]

    async def run_worker_until_settled(self, definition: ScheduleDefinition, expected: int) -> None:
        """Bring a worker back and wait until the schedule's runs are all recorded and finished."""
        worker = build_worker(
            self.client,
            self.task_queue,
            PostgresExecutionStore(self.engine),
            default_registry(MockProvider),
        )
        async with worker:
            await self._wait(
                lambda: len(self.rows(definition)) == expected
                and all(r.status in TERMINAL for r in self.rows(definition)),
                f"{expected} scheduled executions to finish",
            )

    def at(self, hours_ago: int) -> dt.datetime:
        return self.hour - hours_ago * HOUR


@pytest.fixture
async def env(engine: Engine) -> AsyncIterator[Env]:  # noqa: F811
    settings = WorkerSettings()
    environment = Env(await connect(settings.temporal_address, settings.temporal_namespace), engine)
    yield environment
    for schedule_id in environment.created:
        await delete_schedule(environment.client, schedule_id)


async def test_an_on_time_scheduled_fire_runs_through_the_interpreter_and_is_recorded(
    env: Env,
) -> None:
    definition = await env.schedule(MissedPolicy.RUN_ONE)
    worker = build_worker(
        env.client,
        env.task_queue,
        PostgresExecutionStore(env.engine),
        default_registry(MockProvider),
    )

    async with worker:
        await trigger_schedule(env.client, definition.temporal_schedule_id)
        await env._wait(
            lambda: [r.status for r in env.rows(definition)] == ["COMPLETED"], "the run"
        )

    [row] = env.rows(definition)
    assert row.trigger_type == "schedule"
    assert row.scheduled_for is not None
    assert abs(row.scheduled_for - dt.datetime.now(dt.UTC)) < dt.timedelta(minutes=2)
    with env.engine.connect() as conn:
        steps = conn.execute(
            text(
                "select s.node_id, s.status from execution_steps s "
                "join workflow_executions e on e.id = s.execution_id where e.schedule_id = :s "
                "order by s.node_id"
            ),
            {"s": definition.schedule_id},
        ).all()
    assert [tuple(s) for s in steps] == [("double", "COMPLETED"), ("start", "COMPLETED")]


async def test_run_one_executes_only_the_most_recent_missed_run_after_downtime(env: Env) -> None:
    definition = await env.schedule(MissedPolicy.RUN_ONE)
    await env.fire_missed(definition, 2, 1, 0)  # three runs queued while no worker was polling

    await env.run_worker_until_settled(definition, expected=3)

    rows = env.rows(definition)
    assert [(r.scheduled_for, r.status) for r in rows] == [
        (env.at(2), "CANCELLED"),
        (env.at(1), "CANCELLED"),
        (env.at(0), "COMPLETED"),
    ]
    assert [r.error_type for r in rows] == ["MissedSchedule", "MissedSchedule", None]


async def test_skip_drops_every_late_run(env: Env) -> None:
    definition = await env.schedule(MissedPolicy.SKIP)
    await env.fire_missed(definition, 2, 1)

    await env.run_worker_until_settled(definition, expected=2)

    assert [r.status for r in env.rows(definition)] == ["CANCELLED", "CANCELLED"]
    assert {r.error_type for r in env.rows(definition)} == {"MissedSchedule"}


async def test_catch_up_runs_every_missed_run_inside_its_window_once(env: Env) -> None:
    definition = await env.schedule(MissedPolicy.CATCH_UP, window_seconds=6 * 3600)
    await env.fire_missed(definition, 3, 2, 1)

    await env.run_worker_until_settled(definition, expected=3)

    rows = env.rows(definition)
    assert [(r.scheduled_for, r.status) for r in rows] == [
        (env.at(3), "COMPLETED"),
        (env.at(2), "COMPLETED"),
        (env.at(1), "COMPLETED"),
    ]  # one run per missed fire: nothing runs twice


async def test_catch_up_drops_runs_older_than_the_catch_up_window(env: Env) -> None:
    # Runs due 3 hours and 1 hour ago; the window is 2.5 hours.
    definition = await env.schedule(MissedPolicy.CATCH_UP, window_seconds=9000)
    await env.fire_missed(definition, 3, 1)

    await env.run_worker_until_settled(definition, expected=2)

    assert [(r.scheduled_for, r.status) for r in env.rows(definition)] == [
        (env.at(3), "CANCELLED"),
        (env.at(1), "COMPLETED"),
    ]


async def test_a_worker_that_restarts_does_not_run_recovered_runs_twice(env: Env) -> None:
    definition = await env.schedule(MissedPolicy.CATCH_UP, window_seconds=6 * 3600)
    await env.fire_missed(definition, 2, 1)
    await env.run_worker_until_settled(definition, expected=2)
    first = env.rows(definition)

    await env.run_worker_until_settled(definition, expected=2)  # the worker comes up again

    assert env.rows(definition) == first
    info = await describe_schedule(env.client, definition.temporal_schedule_id)
    assert info.action_count == 2
