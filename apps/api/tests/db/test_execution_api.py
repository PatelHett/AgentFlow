"""Seam 4: start, get and cancel executions through the API (auth, roles, organization scope).

Temporal is replaced by a recording fake dispatcher: the API is only a Temporal *client*, and the
real client path is covered by the worker's tests against a real Temporal server.
"""

import uuid
from dataclasses import dataclass, field
from typing import Any, cast

import pytest
from auth_helpers import bearer, login, login_headers
from db_support import Builder
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.orm import Session

from agentflow_execution import ExecutionRequest
from app.api.dependencies import get_execution_dispatcher


@dataclass
class FakeDispatcher:
    started: list[ExecutionRequest] = field(default_factory=list)
    cancelled: list[str] = field(default_factory=list)
    fail_start: bool = False
    workflow_exists: bool = True

    def start(self, request: ExecutionRequest) -> None:
        if self.fail_start:
            raise ConnectionError("temporal is down")
        self.started.append(request)

    def cancel(self, workflow_id: str) -> bool:
        self.cancelled.append(workflow_id)
        return self.workflow_exists


@dataclass
class Tenant:
    org: uuid.UUID
    workflow: uuid.UUID
    version: uuid.UUID
    headers: dict[str, str]
    viewer_headers: dict[str, str]

    def base(self) -> str:
        return f"/organizations/{self.org}"


def make_tenant(client: TestClient, build: Builder, name: str) -> Tenant:
    org = build.org()
    workflow = build.workflow(org, build.project(org))
    version = build.version(org, workflow)
    members = {}
    for role in ("editor", "viewer"):
        email = f"{name}-{role}@example.com"
        user_id = client.get("/auth/me", headers=bearer(login(client, email))).json()["user_id"]
        build.member(org, uuid.UUID(user_id), role)
        members[role] = login_headers(client, email)
    return Tenant(org, workflow, version, members["editor"], members["viewer"])


@pytest.fixture
def dispatcher(client: TestClient) -> FakeDispatcher:
    fake = FakeDispatcher()
    cast(FastAPI, client.app).dependency_overrides[get_execution_dispatcher] = lambda: fake
    return fake


@pytest.fixture
def alpha(client: TestClient, build: Builder, dispatcher: FakeDispatcher) -> Tenant:
    return make_tenant(client, build, "alpha")


@pytest.fixture
def beta(client: TestClient, build: Builder) -> Tenant:
    return make_tenant(client, build, "beta")


def start(client: TestClient, tenant: Tenant, **body: Any) -> Any:  # noqa: ANN401
    payload = {"workflow_id": str(tenant.workflow), **body}
    return client.post(f"{tenant.base()}/executions", headers=tenant.headers, json=payload)


def test_an_editor_starts_an_execution_of_the_latest_version(
    client: TestClient, alpha: Tenant, dispatcher: FakeDispatcher, build: Builder
) -> None:
    latest = build.version(alpha.org, alpha.workflow, number=2)

    response = start(client, alpha, input={"n": 3})

    assert response.status_code == 201
    body = response.json()
    assert body["status"] == "PENDING"
    assert body["workflow_version_id"] == str(latest)
    assert body["temporal_workflow_id"] == f"execution-{body['id']}"
    assert body["input"] == {"n": 3}
    [request] = dispatcher.started
    assert str(request.execution_id) == body["id"]
    assert (request.organization_id, request.workflow_id, request.workflow_version_id) == (
        alpha.org,
        alpha.workflow,
        latest,
    )
    assert request.trigger_input == {"n": 3}
    assert request.trigger_type == "manual"


def test_a_specific_version_of_the_workflow_can_be_run(
    client: TestClient, alpha: Tenant, dispatcher: FakeDispatcher, build: Builder
) -> None:
    build.version(alpha.org, alpha.workflow, number=2)

    response = start(client, alpha, version_id=str(alpha.version))

    assert response.status_code == 201
    assert response.json()["workflow_version_id"] == str(alpha.version)
    assert dispatcher.started[0].workflow_version_id == alpha.version


def test_run_again_starts_the_same_version_with_the_same_input_as_a_past_run(
    client: TestClient, alpha: Tenant, dispatcher: FakeDispatcher, build: Builder
) -> None:
    first = start(client, alpha, input={"city": "Pune", "n": 2}).json()
    build.version(alpha.org, alpha.workflow, number=2)  # a newer version was saved since

    # The web "Run again" button sends the past run's own fields back.
    again = start(
        client, alpha, workflow_version_id=first["workflow_version_id"], input=first["input"]
    )

    assert again.status_code == 201, again.text
    body = again.json()
    assert body["id"] != first["id"]
    assert body["workflow_version_id"] == str(alpha.version)
    assert body["input"] == {"city": "Pune", "n": 2}
    assert dispatcher.started[-1].workflow_version_id == alpha.version


def test_an_archived_workflow_cannot_be_run_again(
    client: TestClient, alpha: Tenant, dispatcher: FakeDispatcher
) -> None:
    deleted = client.delete(f"{alpha.base()}/workflows/{alpha.workflow}", headers=alpha.headers)
    assert deleted.status_code in (200, 204), deleted.text

    response = start(client, alpha, workflow_version_id=str(alpha.version))

    assert response.status_code == 409
    assert dispatcher.started == []


def test_viewers_cannot_start_and_nothing_is_created_or_dispatched(
    client: TestClient, alpha: Tenant, dispatcher: FakeDispatcher, session: Session
) -> None:
    response = client.post(
        f"{alpha.base()}/executions",
        headers=alpha.viewer_headers,
        json={"workflow_id": str(alpha.workflow)},
    )

    assert response.status_code == 403
    assert dispatcher.started == []
    count = session.execute(text("select count(*) from workflow_executions")).scalar_one()
    assert count == 0


def test_viewers_can_read_an_execution_with_its_steps(
    client: TestClient, alpha: Tenant, build: Builder, session: Session
) -> None:
    execution_id = uuid.UUID(start(client, alpha).json()["id"])
    build.step(alpha.org, execution_id, node_id="fetch", attempt=1, status="FAILED")
    build.step(alpha.org, execution_id, node_id="fetch", attempt=2, status="COMPLETED")

    response = client.get(f"{alpha.base()}/executions/{execution_id}", headers=alpha.viewer_headers)

    assert response.status_code == 200
    body = response.json()
    assert body["id"] == str(execution_id)
    assert [(s["node_id"], s["attempt"], s["status"]) for s in body["steps"]] == [
        ("fetch", 1, "FAILED"),
        ("fetch", 2, "COMPLETED"),
    ]


def rerun(client: TestClient, tenant: Tenant, execution_id: str, **kw: Any) -> Any:  # noqa: ANN401
    headers = kw.get("headers", tenant.headers)
    return client.post(f"{tenant.base()}/executions/{execution_id}/rerun", headers=headers)


def test_rerun_starts_the_same_version_with_the_stored_input_not_the_redacted_view(
    client: TestClient, alpha: Tenant, dispatcher: FakeDispatcher, build: Builder
) -> None:
    secret_input = {"api_key": "sk-live-abcdef0123456789", "notes": "x" * 2000}
    first = start(client, alpha, input=secret_input).json()
    assert first["input"] != secret_input  # the read view is redacted and truncated
    build.version(alpha.org, alpha.workflow, number=2)  # a newer version was saved since

    again = rerun(client, alpha, first["id"])

    assert again.status_code == 201, again.text
    body = again.json()
    assert body["id"] != first["id"]
    assert body["workflow_version_id"] == str(alpha.version)
    assert body["trigger_type"] == "manual"
    request = dispatcher.started[-1]
    assert request.workflow_version_id == alpha.version
    assert request.trigger_input == secret_input


def test_rerun_is_refused_for_viewers_archived_workflows_and_other_organizations(
    client: TestClient, alpha: Tenant, beta: Tenant, dispatcher: FakeDispatcher
) -> None:
    first = start(client, alpha, input={"n": 1}).json()
    started = len(dispatcher.started)

    assert rerun(client, alpha, first["id"], headers=alpha.viewer_headers).status_code == 403
    other = client.post(f"{beta.base()}/executions/{first['id']}/rerun", headers=beta.headers)
    assert other.status_code == 404
    client.delete(f"{alpha.base()}/workflows/{alpha.workflow}", headers=alpha.headers)
    assert rerun(client, alpha, first["id"]).status_code == 409
    assert len(dispatcher.started) == started


def test_cancel_asks_temporal_to_cancel_and_returns_accepted(
    client: TestClient, alpha: Tenant, dispatcher: FakeDispatcher
) -> None:
    created = start(client, alpha).json()

    response = client.post(
        f"{alpha.base()}/executions/{created['id']}/cancel", headers=alpha.headers
    )

    assert response.status_code == 202
    assert dispatcher.cancelled == [created["temporal_workflow_id"]]
    assert response.json()["id"] == created["id"]


def test_cancelling_an_execution_whose_workflow_never_started_cancels_it_directly(
    client: TestClient, alpha: Tenant, dispatcher: FakeDispatcher
) -> None:
    created = start(client, alpha).json()
    dispatcher.workflow_exists = False

    response = client.post(
        f"{alpha.base()}/executions/{created['id']}/cancel", headers=alpha.headers
    )

    assert response.status_code == 202
    assert response.json()["status"] == "CANCELLED"


def test_a_finished_execution_cannot_be_cancelled(
    client: TestClient, alpha: Tenant, dispatcher: FakeDispatcher, session: Session
) -> None:
    created = start(client, alpha).json()
    session.execute(
        text(
            "update workflow_executions set status = 'COMPLETED', started_at = now(), "
            "finished_at = now() where id = :e"
        ),
        {"e": created["id"]},
    )

    response = client.post(
        f"{alpha.base()}/executions/{created['id']}/cancel", headers=alpha.headers
    )

    assert response.status_code == 409
    assert dispatcher.cancelled == []


def test_viewers_cannot_cancel(
    client: TestClient, alpha: Tenant, dispatcher: FakeDispatcher
) -> None:
    created = start(client, alpha).json()

    response = client.post(
        f"{alpha.base()}/executions/{created['id']}/cancel", headers=alpha.viewer_headers
    )

    assert response.status_code == 403
    assert dispatcher.cancelled == []


def test_another_organizations_executions_and_workflows_are_not_found(
    client: TestClient, alpha: Tenant, beta: Tenant, dispatcher: FakeDispatcher
) -> None:
    foreign = start(client, beta).json()
    dispatcher.started.clear()

    read_via_own_org = client.get(
        f"{alpha.base()}/executions/{foreign['id']}", headers=alpha.headers
    )
    cancel_via_own_org = client.post(
        f"{alpha.base()}/executions/{foreign['id']}/cancel", headers=alpha.headers
    )
    read_via_their_org = client.get(
        f"{beta.base()}/executions/{foreign['id']}", headers=alpha.headers
    )
    start_their_workflow = client.post(
        f"{alpha.base()}/executions",
        headers=alpha.headers,
        json={"workflow_id": str(beta.workflow)},
    )
    run_their_version = start(client, alpha, version_id=str(beta.version))

    assert read_via_own_org.status_code == 404
    assert cancel_via_own_org.status_code == 404
    assert read_via_their_org.status_code == 404
    assert start_their_workflow.status_code == 404
    assert run_their_version.status_code == 404
    assert dispatcher.started == [] and dispatcher.cancelled == []


def test_unauthenticated_requests_are_rejected(client: TestClient, alpha: Tenant) -> None:
    created = start(client, alpha).json()
    base = f"{alpha.base()}/executions"

    assert client.post(base, json={"workflow_id": str(alpha.workflow)}).status_code == 401
    assert client.get(f"{base}/{created['id']}").status_code == 401
    assert client.post(f"{base}/{created['id']}/cancel").status_code == 401


def test_a_workflow_without_versions_cannot_be_run(
    client: TestClient, alpha: Tenant, build: Builder, dispatcher: FakeDispatcher
) -> None:
    bare = build.workflow(alpha.org, build.project(alpha.org))

    response = client.post(
        f"{alpha.base()}/executions", headers=alpha.headers, json={"workflow_id": str(bare)}
    )

    assert response.status_code == 409
    assert dispatcher.started == []


def test_when_temporal_is_unreachable_the_execution_is_recorded_as_failed(
    client: TestClient, alpha: Tenant, dispatcher: FakeDispatcher, session: Session
) -> None:
    dispatcher.fail_start = True

    response = start(client, alpha)

    assert response.status_code == 503
    row = session.execute(text("select status, error from workflow_executions")).one()
    assert row.status == "FAILED"
    assert row.error["type"] == "DispatchFailed"
