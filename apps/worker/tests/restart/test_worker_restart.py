"""Seam 2: kill a real worker mid-run, restart it, the execution still completes.

Runs against the compose Temporal (AGENTFLOW_TEMPORAL_ADDRESS, default localhost:7233) with a
unique task queue and workflow id per run, and the migrated Postgres. The workers are real
processes (`slow_worker.py`), killed with SIGKILL, not asyncio tasks.
"""

import asyncio
import contextlib
import json
import os
import subprocess
import sys
import uuid
from collections.abc import AsyncIterator, Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from execution_support import edge, graph, linear, node, trigger
from pg_fixtures import engine, throwaway_database  # noqa: F401
from sqlalchemy import Engine, text
from sqlalchemy.orm import Session
from temporalio.client import Client
from temporalio.service import RPCError

from agentflow_execution import (
    ExecutionRequest,
    ExecutionResult,
    ExecutionStatus,
    connect,
    start_execution,
    workflow_id_for,
)
from worker.config import WorkerSettings
from worker.healthcheck import worker_is_polling

pytestmark = pytest.mark.anyio
HERE = Path(__file__).parent


@pytest.fixture
def state_dir(tmp_path: Path) -> Path:
    return tmp_path


class Procs:
    def __init__(self, env: dict[str, str]) -> None:
        self.env = env
        self.running: list[subprocess.Popen[bytes]] = []

    def spawn(self, script: str = "slow_worker.py") -> subprocess.Popen[bytes]:
        proc = subprocess.Popen([sys.executable, str(HERE / script)], env=self.env)  # noqa: S603
        self.running.append(proc)
        return proc

    def cleanup(self) -> None:
        for proc in self.running:
            if proc.poll() is None:
                proc.kill()
            proc.wait()


@pytest.fixture
def procs(state_dir: Path, throwaway_database_url: str, task_queue: str) -> Iterator[Procs]:
    settings = WorkerSettings()
    env = {
        **os.environ,
        "RESTART_TEST_DIR": str(state_dir),
        "AGENTFLOW_DATABASE_URL": throwaway_database_url,
        "AGENTFLOW_TASK_QUEUE": task_queue,
        "AGENTFLOW_TEMPORAL_ADDRESS": settings.temporal_address,
        "AGENTFLOW_TEMPORAL_NAMESPACE": settings.temporal_namespace,
    }
    holder = Procs(env)
    yield holder
    holder.cleanup()


@pytest.fixture
def task_queue() -> str:
    return f"restart-test-{uuid.uuid4().hex}"


@pytest.fixture
def throwaway_database_url(engine: Engine) -> str:
    return engine.url.render_as_string(hide_password=False)


async def wait_for(condition: Callable[[], bool], timeout: float = 30.0) -> None:
    deadline = asyncio.get_running_loop().time() + timeout
    while not condition():
        if asyncio.get_running_loop().time() > deadline:
            raise TimeoutError("condition not met in time")
        await asyncio.sleep(0.1)


def seed_execution(
    engine: Engine,
    definition: dict[str, Any] | None = None,
    trigger_input: dict[str, Any] | None = None,
) -> ExecutionRequest:
    definition = definition or linear(
        node("slow", "action.transform", {"expression": "1"}, timeout_seconds=4, max_attempts=3),
        node("after", "action.transform", {"expression": "value + 1"}),
    )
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
        version = session.execute(
            text(
                "insert into workflow_versions "
                "(organization_id, workflow_id, version_number, definition) "
                "values (:o, :w, 1, cast(:d as jsonb)) returning id"
            ),
            {"o": org, "w": workflow, "d": json.dumps(definition)},
        ).scalar_one()
        execution = uuid.uuid4()
        session.execute(
            text(
                "insert into workflow_executions "
                "(id, organization_id, workflow_id, workflow_version_id, trigger_type, "
                " temporal_workflow_id) values (:e, :o, :w, :v, 'manual', :t)"
            ),
            {
                "e": execution,
                "o": org,
                "w": workflow,
                "v": version,
                "t": workflow_id_for(execution),
            },
        )
        session.commit()
    return ExecutionRequest(
        organization_id=org,
        execution_id=execution,
        workflow_id=workflow,
        workflow_version_id=version,
        trigger_input=trigger_input or {},
    )


@pytest.fixture
async def temporal() -> AsyncIterator[Client]:
    settings = WorkerSettings()
    yield await connect(settings.temporal_address, settings.temporal_namespace)


async def test_an_execution_survives_a_killed_worker_and_completes_after_restart(
    engine: Engine, procs: Procs, state_dir: Path, task_queue: str, temporal: Client
) -> None:
    request = seed_execution(engine)
    handle = temporal.get_workflow_handle(
        workflow_id_for(request.execution_id), result_type=ExecutionResult
    )
    first = procs.spawn()
    try:
        await start_execution(temporal, request, task_queue=task_queue)
        await wait_for(lambda: any(state_dir.glob("started-*")))
        assert first.poll() is None
        assert await worker_is_polling(temporal, task_queue)

        first.kill()  # SIGKILL mid-activity: no graceful shutdown, no cleanup
        first.wait()
        (state_dir / "release").touch()
        procs.spawn()

        result = await asyncio.wait_for(handle.result(), timeout=60)
    finally:
        with contextlib.suppress(RPCError):  # already completed: nothing to clean up
            await handle.terminate("test cleanup")
    assert result.status == ExecutionStatus.COMPLETED
    assert result.output == {"after": {"value": 1}}  # the node after the killed one ran too
    with engine.connect() as conn:
        run = conn.execute(
            text("select status from workflow_executions where id = :e"),
            {"e": request.execution_id},
        ).scalar_one()
        steps = conn.execute(
            text(
                "select node_id, attempt, status from execution_steps "
                "where execution_id = :e order by node_id, attempt"
            ),
            {"e": request.execution_id},
        ).all()
    assert run == "COMPLETED"
    slow = [(a, s) for n, a, s in steps if n == "slow"]
    assert slow == [
        (1, "FAILED"),
        (2, "COMPLETED"),
    ]  # the killed attempt is closed, not left RUNNING


async def test_a_for_each_killed_mid_loop_resumes_without_rerunning_completed_items(
    engine: Engine, procs: Procs, state_dir: Path, task_queue: str, temporal: Client
) -> None:
    """ADR-024: completed iterations are replayed from history/storage, never re-run."""
    loop = node(
        "loop",
        "control.for_each",
        {
            "items": "{{ payload.items }}",
            "body": {
                "nodes": [
                    node(
                        "b1",
                        "action.transform",
                        {"expression": "1"},
                        timeout_seconds=4,
                        max_attempts=3,
                    )
                ],
                "edges": [],
            },
        },
    )
    definition = graph([trigger(), loop], [edge("start", "loop")])
    request = seed_execution(engine, definition, {"items": [0, 1, 2, 3]})
    handle = temporal.get_workflow_handle(
        workflow_id_for(request.execution_id), result_type=ExecutionResult
    )
    first = procs.spawn("foreach_worker.py")
    try:
        await start_execution(temporal, request, task_queue=task_queue)
        await wait_for(lambda: any(state_dir.glob("blocked-*")))

        first.kill()
        first.wait()
        (state_dir / "release").touch()
        procs.spawn("foreach_worker.py")

        result = await asyncio.wait_for(handle.result(), timeout=90)
    finally:
        with contextlib.suppress(RPCError):
            await handle.terminate("test cleanup")
    assert result.status == ExecutionStatus.COMPLETED
    assert result.output == {
        "loop": {"results": [{"n": 0}, {"n": 1}, {"n": 2}, {"n": 3}], "count": 4, "failed": 0}
    }
    ran = [int(line.split()[0]) for line in (state_dir / "items.log").read_text().splitlines()]
    assert ran.count(0) == 1  # completed before the kill: not re-run
    assert ran.count(1) == 1
    assert ran.count(3) == 1
    assert ran.count(2) == 2  # interrupted by the kill, retried once
