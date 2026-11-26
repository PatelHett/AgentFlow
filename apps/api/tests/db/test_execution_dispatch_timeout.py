"""A dispatch that times out may still have started the workflow: never FAIL a running execution.

Temporal is replaced by a fake that records the start and then times out, like a real client
whose response is lost after the server accepted the request.
"""

import datetime as dt
import uuid
from dataclasses import dataclass, field
from typing import cast

import pytest
from db_support import Builder
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.orm import Session
from test_execution_api import Tenant, make_tenant, start

from agentflow_execution import ExecutionRequest, WorkflowOutcome
from app.api.dependencies import get_execution_dispatcher
from app.models.enums import Role
from app.repositories.scoped import OrgScope
from app.services.executions import ExecutionService


@dataclass
class TimeoutAfterStartDispatcher:
    """start() reaches the engine and then the call times out; ``is_started`` asks the engine."""

    started_ids: set[str] = field(default_factory=set)
    start_reaches_engine: bool = True
    describe_fails: bool = False

    def start(self, request: ExecutionRequest) -> None:
        if self.start_reaches_engine:
            self.started_ids.add(f"execution-{request.execution_id}")
        raise TimeoutError("start timed out")

    def cancel(self, workflow_id: str) -> bool:
        return workflow_id in self.started_ids

    def is_started(self, workflow_id: str) -> bool:
        if self.describe_fails:
            raise ConnectionError("temporal unreachable")
        return workflow_id in self.started_ids


@pytest.fixture
def engine(client: TestClient) -> TimeoutAfterStartDispatcher:
    fake = TimeoutAfterStartDispatcher()
    cast(FastAPI, client.app).dependency_overrides[get_execution_dispatcher] = lambda: fake
    return fake


def _row(session: Session, tenant: Tenant) -> tuple[str, dict[str, str] | None]:
    status, error = session.execute(
        text(
            "select status, error from workflow_executions "
            "where organization_id = :org order by created_at desc limit 1"
        ),
        {"org": tenant.org},
    ).one()
    return status, error


def test_a_timeout_after_the_workflow_started_does_not_fail_the_execution(
    client: TestClient, build: Builder, engine: TimeoutAfterStartDispatcher, session: Session
) -> None:
    tenant = make_tenant(client, build, "timeout-started")

    response = start(client, tenant)

    assert response.status_code == 201
    assert response.json()["status"] == "PENDING"
    session.expire_all()
    status, error = _row(session, tenant)
    assert (status, error) == ("PENDING", None)


def test_a_timeout_when_the_workflow_never_started_fails_the_execution(
    client: TestClient, build: Builder, engine: TimeoutAfterStartDispatcher, session: Session
) -> None:
    engine.start_reaches_engine = False
    tenant = make_tenant(client, build, "timeout-lost")

    response = start(client, tenant)

    assert response.status_code == 503
    session.expire_all()
    status, error = _row(session, tenant)
    assert status == "FAILED"
    assert error is not None
    assert error["type"] == "DispatchFailed"


def test_when_the_engine_cannot_say_the_execution_is_left_for_reconciliation(
    client: TestClient, build: Builder, engine: TimeoutAfterStartDispatcher, session: Session
) -> None:
    engine.describe_fails = True
    tenant = make_tenant(client, build, "timeout-unknown")

    response = start(client, tenant)

    assert response.status_code == 503
    session.expire_all()
    status, _ = _row(session, tenant)
    assert status == "PENDING"  # never FAILED while a workflow may be running


# --- reconciliation: a terminated workflow must not leave its row open ---------------------


@dataclass
class OutcomeDispatcher:
    outcomes: dict[str, WorkflowOutcome]

    def start(self, request: ExecutionRequest) -> None: ...

    def cancel(self, workflow_id: str) -> bool:
        return True

    def workflow_outcome(self, workflow_id: str) -> WorkflowOutcome:
        return self.outcomes.get(workflow_id, WorkflowOutcome.MISSING)


def test_open_executions_of_closed_workflows_are_reconciled_with_a_reason(
    client: TestClient, build: Builder, session: Session
) -> None:
    tenant = make_tenant(client, build, "reconcile")
    terminated = build.execution(
        tenant.org,
        tenant.workflow,
        tenant.version,
        status="RUNNING",
        temporal_workflow_id="execution-terminated",
    )
    alive = build.execution(
        tenant.org,
        tenant.workflow,
        tenant.version,
        status="RUNNING",
        temporal_workflow_id="execution-alive",
    )
    session.execute(text("update workflow_executions set created_at = now() - interval '1 day'"))
    session.commit()
    dispatcher = OutcomeDispatcher(
        {
            "execution-terminated": WorkflowOutcome.TERMINATED,
            "execution-alive": WorkflowOutcome.RUNNING,
        }
    )
    service = ExecutionService(
        session,
        OrgScope(tenant.org, uuid.uuid4(), Role.EDITOR),
        lambda: dt.datetime.now(dt.UTC),
        dispatcher,
        3600,
    )

    reconciled = service.reconcile_open_executions(grace_seconds=0)

    assert reconciled == [terminated]
    rows = {
        row.id: row.status
        for row in session.execute(
            text("select id, status from workflow_executions where organization_id = :o"),
            {"o": tenant.org},
        )
    }
    assert rows[terminated] == "FAILED"
    assert rows[alive] == "RUNNING"
    error = session.execute(
        text("select error from workflow_executions where id = :e"), {"e": terminated}
    ).scalar_one()
    assert error["type"] == "ExecutionTerminated"
    assert error["reconciled"] is True
