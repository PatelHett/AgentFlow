"""Harness for scheduling tests that cross the worker and the API (ADR-015, ADR-017).

A real Temporal, the worker's Postgres store on a migrated throwaway database, and the real
FastAPI app on the same database (committed sessions), so a test can fire a schedule and then
read what the API shows: history, events and usage. Every Temporal schedule is deleted afterwards.
"""

import asyncio
import datetime as dt
import json
import uuid
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from typing import Any

from cryptography.fernet import Fernet
from execution_support import linear, node
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import Engine, text
from sqlalchemy.orm import Session
from temporalio.client import Client

from agentflow_execution import (
    MissedPolicy,
    ScheduleDefinition,
    backfill_schedule,
    create_schedule,
    delete_schedule,
    describe_schedule,
)
from agentflow_llm import MockProvider
from app.api.dependencies import get_db_session, get_settings
from app.core.config import Settings
from app.main import create_app
from worker.postgres_store import PostgresExecutionStore
from worker.registry import NodeRegistry, default_registry
from worker.runtime import build_worker

TERMINAL = ("COMPLETED", "FAILED", "CANCELLED")


def api_settings(engine: Engine) -> Settings:
    return Settings(
        _env_file=None,
        environment="test",
        database_url=engine.url.render_as_string(hide_password=False),
        auth_signing_key=SecretStr("test-only-signing-key-0123456789-abcdefghijklmnop"),
        billing_webhook_secret=SecretStr("test-only-billing-webhook-secret-0123456789"),
        encryption_keys=SecretStr(f"test-key:{Fernet.generate_key().decode()}"),
    )


def make_api(engine: Engine) -> Iterator[TestClient]:
    app = create_app()
    settings = api_settings(engine)

    def session_dependency() -> Iterator[Session]:
        with Session(engine) as session:
            yield session

    app.dependency_overrides[get_settings] = lambda: settings
    app.dependency_overrides[get_db_session] = session_dependency
    with TestClient(app) as test_client:
        yield test_client


@dataclass
class World:
    """One organization with a runnable workflow, an owner and an API client."""

    client: Client
    engine: Engine
    api: TestClient
    task_queue: str = field(default_factory=lambda: f"adr015-quota-{uuid.uuid4().hex}")
    created: list[str] = field(default_factory=list)

    def __post_init__(self) -> None:
        definition = linear(node("double", "action.transform", {"expression": "1 + 1"}))
        with Session(self.engine) as session:
            self.org = session.execute(
                text("insert into organizations (name, slug) values (:s, :s) returning id"),
                {"s": f"org-{uuid.uuid4().hex[:12]}"},
            ).scalar_one()
            project = session.execute(
                text("insert into projects (organization_id, name) values (:o, 'p') returning id"),
                {"o": self.org},
            ).scalar_one()
            self.workflow = session.execute(
                text(
                    "insert into workflows (organization_id, project_id, name) "
                    "values (:o, :p, 'w') returning id"
                ),
                {"o": self.org, "p": project},
            ).scalar_one()
            self.version = session.execute(
                text(
                    "insert into workflow_versions "
                    "(organization_id, workflow_id, version_number, definition) "
                    "values (:o, :w, 1, cast(:d as jsonb)) returning id"
                ),
                {"o": self.org, "w": self.workflow, "d": json.dumps(definition)},
            ).scalar_one()
            session.commit()
        email = f"{uuid.uuid4().hex[:10]}@example.com"
        login = self.api.post("/auth/login", json={"credential": f"dev:{email}:Test User"})
        assert login.status_code == 200, login.text
        self.headers = {"Authorization": f"Bearer {login.json()['access_token']}"}
        with Session(self.engine) as session:
            session.execute(
                text(
                    "insert into organization_members (organization_id, user_id, role) "
                    "select :o, id, 'owner' from users where email = :e"
                ),
                {"o": self.org, "e": email},
            )
            session.commit()

    def url(self, suffix: str = "") -> str:
        return f"/organizations/{self.org}{suffix}"

    def get(self, suffix: str) -> Any:  # noqa: ANN401 - JSON
        response = self.api.get(self.url(suffix), headers=self.headers)
        assert response.status_code == 200, response.text
        return response.json()

    async def schedule(
        self,
        policy: MissedPolicy = MissedPolicy.RUN_ONE,
        *,
        cron: str = "0 * * * *",
        timezone: str = "UTC",
        timeout_seconds: int | None = None,
        late_grace_seconds: int = 3600,
        created_at: dt.datetime | None = None,
    ) -> ScheduleDefinition:
        definition = ScheduleDefinition(
            organization_id=self.org,
            workflow_id=self.workflow,
            schedule_id=uuid.uuid4(),
            name="quota",
            cron=cron,
            timezone=timezone,
            enabled=False,  # fires come from trigger/backfill, never from the clock
            missed_policy=policy,
            late_grace_seconds=late_grace_seconds,
            timeout_seconds=timeout_seconds,
        )
        with Session(self.engine) as session:
            session.execute(
                text(
                    "insert into workflow_schedules (id, organization_id, workflow_id, name, cron, "
                    "timezone, enabled, missed_policy, catchup_window_seconds, "
                    "temporal_schedule_id, created_at) values (:i, :o, :w, 'quota', :c, :z, false, "
                    ":p, 86400, :t, coalesce(:ca, now()))"
                ),
                {
                    "i": definition.schedule_id,
                    "o": self.org,
                    "w": self.workflow,
                    "c": cron,
                    "z": timezone,
                    "p": policy.value,
                    "t": definition.temporal_schedule_id,
                    "ca": created_at,
                },
            )
            session.commit()
        self.created.append(definition.temporal_schedule_id)
        await create_schedule(self.client, definition, task_queue=self.task_queue)
        return definition

    def worker(self, registry: NodeRegistry | None = None) -> Any:  # noqa: ANN401 - a context manager
        return build_worker(
            self.client,
            self.task_queue,
            PostgresExecutionStore(self.engine),
            registry or default_registry(MockProvider),
        )

    async def wait(self, condition: Callable[[], bool], what: str, timeout: float = 40) -> None:
        deadline = asyncio.get_running_loop().time() + timeout
        while not condition():
            if asyncio.get_running_loop().time() > deadline:
                raise TimeoutError(f"timed out waiting for {what}")
            await asyncio.sleep(0.2)

    def history(self, definition: ScheduleDefinition) -> list[dict[str, Any]]:
        """The API's scheduled-execution history, newest first."""
        body = self.get(f"/schedules/{definition.schedule_id}/executions?limit=100")
        assert isinstance(body, list)
        return body

    def seed_executions(self, count: int, *, status: str = "COMPLETED") -> None:
        """Manual runs already in the books (as the quota sees them)."""
        with Session(self.engine) as session:
            session.execute(
                text(
                    "insert into workflow_executions (organization_id, workflow_id, "
                    "workflow_version_id, trigger_type, temporal_workflow_id, status) "
                    "select :o, :w, :v, 'manual', 'seed-' || gen_random_uuid()::text, :s "
                    "from generate_series(1, :n)"
                ),
                {"o": self.org, "w": self.workflow, "v": self.version, "s": status, "n": count},
            )
            session.commit()

    def seed_tokens(self, tokens: int) -> None:
        """One completed agent step that used ``tokens`` tokens this month."""
        with Session(self.engine) as session:
            execution = session.execute(
                text(
                    "insert into workflow_executions (organization_id, workflow_id, "
                    "workflow_version_id, trigger_type, temporal_workflow_id, status) "
                    "values (:o, :w, :v, 'manual', 'seed-' || gen_random_uuid()::text, "
                    "'COMPLETED') returning id"
                ),
                {"o": self.org, "w": self.workflow, "v": self.version},
            ).scalar_one()
            session.execute(
                text(
                    "insert into execution_steps (organization_id, execution_id, node_id, "
                    "attempt, status, details) values (:o, :e, 'agent', 1, 'COMPLETED', "
                    "cast(:d as jsonb))"
                ),
                {
                    "o": self.org,
                    "e": execution,
                    "d": json.dumps({"prompt_tokens": tokens, "completion_tokens": 0}),
                },
            )
            session.commit()

    async def fire_missed(self, definition: ScheduleDefinition, hours: int) -> None:
        """Temporal starts ``hours`` runs (due 1..hours hours ago) while no worker polls."""
        now = dt.datetime.now(dt.UTC)
        hour = now.replace(minute=0, second=0, microsecond=0)
        for n in range(1, hours + 1):
            due = hour - n * dt.timedelta(hours=1)
            await backfill_schedule(
                self.client,
                definition.temporal_schedule_id,
                start=due - dt.timedelta(seconds=30),
                end=due + dt.timedelta(seconds=30),
            )
        await self.wait_for_fires(definition, hours)

    async def backfill(
        self, definition: ScheduleDefinition, start: dt.datetime, end: dt.datetime, fires: int
    ) -> None:
        """Temporal starts every occurrence in [start, end] now and waits for ``fires`` of them."""
        await backfill_schedule(self.client, definition.temporal_schedule_id, start=start, end=end)
        await self.wait_for_fires(definition, fires)

    async def fire_hours_ago(self, definition: ScheduleDefinition, *hours_ago: int) -> None:
        """Queue the runs due at the hour marks ``n`` hours ago (cron ``0 * * * *``)."""
        hour = dt.datetime.now(dt.UTC).replace(minute=0, second=0, microsecond=0)
        for n in hours_ago:
            due = hour - n * dt.timedelta(hours=1)
            await backfill_schedule(
                self.client,
                definition.temporal_schedule_id,
                start=due - dt.timedelta(seconds=30),
                end=due + dt.timedelta(seconds=30),
            )
        await self.wait_for_fires(definition, len(hours_ago))

    async def wait_for_fires(self, definition: ScheduleDefinition, count: int) -> None:
        deadline = asyncio.get_running_loop().time() + 40
        while (
            await describe_schedule(self.client, definition.temporal_schedule_id)
        ).action_count < count:
            if asyncio.get_running_loop().time() > deadline:
                raise TimeoutError("the schedule did not start its runs")
            await asyncio.sleep(0.2)

    async def cleanup(self) -> None:
        for schedule_id in self.created:
            await delete_schedule(self.client, schedule_id)
