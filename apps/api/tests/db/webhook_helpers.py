"""Helpers shared by the ADR-028 webhook trigger tests."""

import hashlib
import hmac
import json
import uuid
from dataclasses import dataclass, field
from typing import Any, cast

import pytest
from auth_helpers import login_headers
from db_support import Builder, FakeClock
from fastapi import FastAPI
from fastapi.testclient import TestClient
from httpx2 import Response
from integration_helpers import ROLES, enroll
from sqlalchemy import text
from sqlalchemy.orm import Session

from agentflow_execution import ExecutionRequest
from app.api.dependencies import get_execution_dispatcher

HOOK_NODE = {
    "id": "hook",
    "type": "trigger.webhook",
    "category": "trigger",
    "config": {},
    "inputs": [],
    "outputs": [{"name": "payload", "type": "object", "required": True}],
    "metadata": {"label": "hook", "description": None, "position": {"x": 0, "y": 0}},
    "execution": {"timeout_seconds": None, "max_attempts": 1, "retry_backoff_seconds": 0},
}
MANUAL_NODE = {**HOOK_NODE, "id": "manual", "type": "trigger.manual"}


def definition(*nodes: dict[str, Any]) -> str:
    return json.dumps({"schema_version": "1.0", "nodes": list(nodes), "edges": []})


@dataclass
class RecordingDispatcher:
    started: list[ExecutionRequest] = field(default_factory=list)
    fail: bool = False

    def start(self, request: ExecutionRequest) -> None:
        if self.fail:
            raise ConnectionError("temporal is down")
        self.started.append(request)

    def cancel(self, workflow_id: str) -> bool:
        return True


@dataclass
class HookOrg:
    id: uuid.UUID
    workflow: uuid.UUID
    version: uuid.UUID
    headers: dict[str, dict[str, str]]

    def url(self, suffix: str = "") -> str:
        return f"/organizations/{self.id}/webhooks{suffix}"


def add_workflow(
    build: Builder, org: uuid.UUID, *nodes: dict[str, Any]
) -> tuple[uuid.UUID, uuid.UUID]:
    """A workflow with one version whose definition has ``nodes`` (default: one webhook trigger)."""
    session = build.session
    workflow = build.workflow(org, build.project(org))
    version = session.execute(
        text(
            "insert into workflow_versions (organization_id, workflow_id, version_number, "
            "definition) values (:o, :w, 1, cast(:d as jsonb)) returning id"
        ),
        {"o": org, "w": workflow, "d": definition(*(nodes or (HOOK_NODE,)))},
    ).scalar_one()
    return workflow, version


def make_hook_org(client: TestClient, build: Builder, tag: str) -> HookOrg:
    org = build.org()
    for role in ROLES:
        enroll(client, build, org, f"{role}-{tag}@example.com", role)
    headers = {role: login_headers(client, f"{role}-{tag}@example.com") for role in ROLES}
    workflow, version = add_workflow(build, org)
    return HookOrg(org, workflow, version, headers)


@pytest.fixture
def hook_dispatcher(client: TestClient) -> RecordingDispatcher:
    fake = RecordingDispatcher()
    cast(FastAPI, client.app).dependency_overrides[get_execution_dispatcher] = lambda: fake
    return fake


@pytest.fixture
def hooks(
    client: TestClient,
    build: Builder,
    hook_dispatcher: RecordingDispatcher,
    real_time_clock: FakeClock,
) -> HookOrg:
    return make_hook_org(client, build, "hooks")


def create_webhook(
    client: TestClient,
    org: HookOrg,
    name: str = "orders",
    role: str = "admin",
    **extra: Any,  # noqa: ANN401
) -> dict[str, Any]:
    response = client.post(
        org.url(),
        headers=org.headers[role],
        json={"workflow_id": str(org.workflow), "name": name, **extra},
    )
    assert response.status_code == 201, response.text
    body: dict[str, Any] = response.json()
    return body


def sign(secret: str, timestamp: int | str, body: bytes) -> str:
    """Written out independently of the code under test: HMAC-SHA256 over ``<ts>.<raw body>``."""
    mac = hmac.new(secret.encode(), f"{timestamp}.".encode() + body, hashlib.sha256)
    return f"v1={mac.hexdigest()}"


def deliver(
    client: TestClient,
    webhook: dict[str, Any],
    body: bytes,
    *,
    clock: FakeClock,
    secret: str | None = None,
    offset: int = 0,
    idempotency_key: str | None = None,
    headers: dict[str, str] | None = None,
) -> Response:
    """POST a signed delivery; ``offset`` shifts the signed timestamp from the clock (seconds)."""
    timestamp = int(clock.now.timestamp()) + offset
    request_headers = {
        "Content-Type": "application/json",
        "X-AgentFlow-Timestamp": str(timestamp),
        "X-AgentFlow-Signature": sign(secret or webhook["secret"], timestamp, body),
    }
    if idempotency_key is not None:
        request_headers["Idempotency-Key"] = idempotency_key
    request_headers.update(headers or {})
    return client.post(f"/hooks/{webhook['public_id']}", content=body, headers=request_headers)


def finish_runs(session: Session, org: uuid.UUID) -> None:
    """Mark the organization's open executions finished, freeing its concurrency slots."""
    session.execute(
        text(
            "update workflow_executions set status = 'COMPLETED', started_at = now(), "
            "finished_at = now() where organization_id = :o and status = 'PENDING'"
        ),
        {"o": org},
    )


def count(session: Session, sql: str, **params: object) -> int:
    return int(session.execute(text(sql), params).scalar_one())
