"""Helpers shared by the ADR-017 billing tests."""

import datetime as dt
import hashlib
import hmac
import json
import time
import uuid
from dataclasses import dataclass, field
from typing import Any, cast

import pytest
from auth_helpers import login_headers
from db_support import TEST_WEBHOOK_SECRET, Builder, FakeClock
from fastapi import FastAPI
from fastapi.testclient import TestClient
from httpx2 import Response
from integration_helpers import ROLES, enroll
from sqlalchemy import text
from sqlalchemy.orm import Session

from agentflow_execution import ExecutionRequest
from app.api.dependencies import get_execution_dispatcher


@dataclass
class RecordingDispatcher:
    started: list[ExecutionRequest] = field(default_factory=list)

    def start(self, request: ExecutionRequest) -> None:
        self.started.append(request)

    def cancel(self, workflow_id: str) -> bool:
        return True


@dataclass
class BillingOrg:
    id: uuid.UUID
    workflow: uuid.UUID
    version: uuid.UUID
    headers: dict[str, dict[str, str]]

    def url(self, suffix: str = "") -> str:
        return f"/organizations/{self.id}{suffix}"


def make_billing_org(client: TestClient, build: Builder, tag: str) -> BillingOrg:
    org, workflow, version = build.runnable()
    for role in ROLES:
        enroll(client, build, org, f"{role}-{tag}@example.com", role)
    headers = {role: login_headers(client, f"{role}-{tag}@example.com") for role in ROLES}
    return BillingOrg(org, workflow, version, headers)


@pytest.fixture
def real_time_clock(clock: FakeClock) -> FakeClock:
    """Rows get the database's real timestamp, so quota periods must follow real time too."""
    clock.now = dt.datetime.now(dt.UTC)
    return clock


@pytest.fixture
def billing_dispatcher(client: TestClient) -> RecordingDispatcher:
    fake = RecordingDispatcher()
    cast(FastAPI, client.app).dependency_overrides[get_execution_dispatcher] = lambda: fake
    return fake


@pytest.fixture
def acme(
    client: TestClient,
    build: Builder,
    billing_dispatcher: RecordingDispatcher,
    real_time_clock: FakeClock,
) -> BillingOrg:
    return make_billing_org(client, build, "acme")


def seed_executions(
    session: Session,
    org: BillingOrg,
    count: int,
    *,
    status: str = "COMPLETED",
    created_at: dt.datetime | None = None,
    step_details: str | None = None,
) -> None:
    """Insert ``count`` executions; with ``step_details`` each gets one agent step."""
    session.execute(
        text(
            "with new_runs as ("
            " insert into workflow_executions (organization_id, workflow_id, workflow_version_id, "
            "  trigger_type, temporal_workflow_id, status, created_at) "
            " select :o, :w, :v, 'manual', 'seed-' || gen_random_uuid()::text, :s, "
            "        coalesce(cast(:c as timestamptz), clock_timestamp()) "
            " from generate_series(1, :n) returning id, organization_id, created_at) "
            "insert into execution_steps (organization_id, execution_id, node_id, attempt, "
            " status, details, created_at) "
            "select organization_id, id, 'agent', 1, 'COMPLETED', cast(:d as jsonb), created_at "
            "from new_runs where cast(:d as text) is not null"
        ),
        {
            "o": org.id,
            "w": org.workflow,
            "v": org.version,
            "s": status,
            "n": count,
            "c": created_at,
            "d": step_details,
        },
    )


def start_run(client: TestClient, org: BillingOrg, role: str = "editor") -> Response:
    return client.post(
        org.url("/executions"), headers=org.headers[role], json={"workflow_id": str(org.workflow)}
    )


def json_of(response: Response) -> dict[str, Any]:
    body: dict[str, Any] = response.json()
    return body


WEBHOOK_URL = "/billing/webhooks/mock"
_event_counter = iter(range(1, 10_000))


def event_body(
    org: BillingOrg | uuid.UUID,
    kind: str = "subscription.updated",
    *,
    plan: str | None = "pro",
    event_id: str | None = None,
    created: float | None = None,
) -> bytes:
    org_id = org.id if isinstance(org, BillingOrg) else org
    data = {"plan": plan} if plan is not None else {}
    return json.dumps(
        {
            "id": event_id or f"evt_{next(_event_counter)}",
            "type": kind,
            "organization_id": str(org_id),
            "created": int(time.time() if created is None else created),  # event time
            "data": data,
        }
    ).encode()


def signature(body: bytes, *, secret: str = TEST_WEBHOOK_SECRET, at: float | None = None) -> str:
    """Written out independently of the code under test: HMAC-SHA256 over ``<t>.<raw body>``."""
    timestamp = int(time.time() if at is None else at)
    mac = hmac.new(secret.encode(), f"{timestamp}.".encode() + body, hashlib.sha256)
    return f"t={timestamp},v1={mac.hexdigest()}"


def deliver(client: TestClient, body: bytes, signature_header: str | None = None) -> Response:
    headers = {"X-Billing-Signature": signature_header or signature(body)}
    return client.post(WEBHOOK_URL, content=body, headers=headers)
