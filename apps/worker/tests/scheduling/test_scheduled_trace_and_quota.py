"""Scheduled fires through the scheduled-run workflow, observed through the API (ADR-015/017).

Real Temporal and Postgres; the worker records and runs each fire, the API shows the result:
schedule history, execution events and the usage numbers.
"""

import asyncio
from collections.abc import AsyncIterator, Iterator

import pytest
from fastapi.testclient import TestClient
from pg_fixtures import engine, store, throwaway_database  # noqa: F401
from scheduled_support import World, make_api
from sqlalchemy import Engine

from agentflow_execution import connect, trigger_schedule, valid_trace_id
from worker.config import WorkerSettings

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
