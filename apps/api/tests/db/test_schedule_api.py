"""Seam 4: schedules, manual runs and scheduled-execution history through the API.

Authentication, roles and organization scoping are the real ones (ADR-004). Temporal is replaced
by recording fakes: the API is only a Temporal *client*, and the real client path (Temporal
Schedules, the scheduled-run workflow and the interpreter) is covered by the worker's tests
against a real Temporal server and Postgres.
"""

import datetime as dt
import json
import uuid
from dataclasses import dataclass, field
from typing import Any, cast

import pytest
from auth_helpers import bearer, login, login_headers
from billing_helpers import real_time_clock  # noqa: F401  (fixture)
from db_support import Builder
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import event, text
from sqlalchemy.orm import Session

from agentflow_execution import ExecutionRequest, ScheduleDefinition, ScheduleExistsError
from app.api.dependencies import get_execution_dispatcher, get_schedule_backend
from app.core.config import Settings
from app.services.schedules import RemoteSchedule

VALID_DEFINITION = {
    "schema_version": "1.0",
    "nodes": [
        {
            "id": "start",
            "type": "trigger.schedule",
            "category": "trigger",
            "config": {"cron": "0 9 * * *", "timezone": "UTC"},
            "inputs": [],
            "outputs": [],
            "metadata": {"label": "start", "description": None, "position": {"x": 0, "y": 0}},
            "execution": {"timeout_seconds": None, "max_attempts": 1, "retry_backoff_seconds": 0},
        }
    ],
    "edges": [],
}


@dataclass
class FakeScheduleBackend:
    """Records what the API asked Temporal to do."""

    schedules: dict[str, ScheduleDefinition] = field(default_factory=dict)
    paused: dict[str, bool] = field(default_factory=dict)
    fail: bool = False

    def _check(self) -> None:
        if self.fail:
            raise ConnectionError("temporal is down")

    def create(self, definition: ScheduleDefinition) -> None:
        self._check()
        key = definition.temporal_schedule_id
        if key in self.schedules:
            raise ScheduleExistsError(key)
        self.schedules[key] = definition
        self.paused[key] = not definition.enabled

    def update(self, definition: ScheduleDefinition) -> None:
        self._check()
        key = definition.temporal_schedule_id
        self.schedules[key] = definition
        self.paused[key] = not definition.enabled

    def set_paused(self, temporal_schedule_id: str, *, paused: bool) -> None:
        self._check()
        self.paused[temporal_schedule_id] = paused

    def delete(self, temporal_schedule_id: str) -> None:
        self._check()
        self.schedules.pop(temporal_schedule_id, None)
        self.paused.pop(temporal_schedule_id, None)

    def describe(self, temporal_schedule_id: str) -> RemoteSchedule | None:
        self._check()
        found = self.schedules.get(temporal_schedule_id)
        if found is None:
            return None
        return RemoteSchedule(found.run_request(), self.paused[temporal_schedule_id])

    def list_ids(self, prefix: str) -> list[str]:
        self._check()
        return sorted(i for i in self.schedules if i.startswith(prefix))


@dataclass
class FakeDispatcher:
    started: list[ExecutionRequest] = field(default_factory=list)

    def start(self, request: ExecutionRequest) -> None:
        self.started.append(request)

    def cancel(self, workflow_id: str) -> bool:
        return True


@dataclass
class Tenant:
    org: uuid.UUID
    workflow: uuid.UUID
    version: uuid.UUID
    headers: dict[str, str]
    viewer_headers: dict[str, str]

    def url(self, path: str = "") -> str:
        return f"/organizations/{self.org}/schedules{path}"


def add_version(
    session: Session,
    org: uuid.UUID,
    workflow: uuid.UUID,
    number: int,
    definition: Any,  # noqa: ANN401
) -> uuid.UUID:
    return cast(
        uuid.UUID,
        session.execute(
            text(
                "insert into workflow_versions (organization_id, workflow_id, version_number, "
                "definition) values (:o, :w, :n, cast(:d as jsonb)) returning id"
            ),
            {"o": org, "w": workflow, "n": number, "d": json.dumps(definition)},
        ).scalar_one(),
    )


def make_tenant(client: TestClient, build: Builder, session: Session, name: str) -> Tenant:
    org = build.org()
    workflow = build.workflow(org, build.project(org))
    version = add_version(session, org, workflow, 1, VALID_DEFINITION)
    members = {}
    for role in ("editor", "viewer"):
        email = f"{name}-{role}@example.com"
        user_id = client.get("/auth/me", headers=bearer(login(client, email))).json()["user_id"]
        build.member(org, uuid.UUID(user_id), role)
        members[role] = login_headers(client, email)
    return Tenant(org, workflow, version, members["editor"], members["viewer"])


@pytest.fixture
def backend(client: TestClient) -> FakeScheduleBackend:
    fake = FakeScheduleBackend()
    cast(FastAPI, client.app).dependency_overrides[get_schedule_backend] = lambda: fake
    return fake


@pytest.fixture
def dispatcher(client: TestClient) -> FakeDispatcher:
    fake = FakeDispatcher()
    cast(FastAPI, client.app).dependency_overrides[get_execution_dispatcher] = lambda: fake
    return fake


@pytest.fixture
def alpha(
    client: TestClient, build: Builder, session: Session, backend: FakeScheduleBackend
) -> Tenant:
    return make_tenant(client, build, session, "alpha")


@pytest.fixture
def beta(client: TestClient, build: Builder, session: Session) -> Tenant:
    return make_tenant(client, build, session, "beta")


def create(client: TestClient, tenant: Tenant, **body: Any) -> Any:  # noqa: ANN401
    payload = {
        "workflow_id": str(tenant.workflow),
        "cron": "0 9 * * *",
        "timezone": "UTC",
        **body,
    }
    return client.post(tenant.url(), headers=tenant.headers, json=payload)


def created_id(client: TestClient, tenant: Tenant, **body: Any) -> str:  # noqa: ANN401
    response = create(client, tenant, **body)
    assert response.status_code == 201, response.text
    return cast(str, response.json()["id"])


# --- create, read, list ----------------------------------------------------------------------


def test_an_editor_creates_a_schedule_that_is_mirrored_into_temporal(
    client: TestClient, alpha: Tenant, backend: FakeScheduleBackend
) -> None:
    response = create(
        client,
        alpha,
        cron="30 8 * * MON-FRI",
        timezone="Europe/London",
        missed_policy="catch_up",
        catchup_window_seconds=7200,
        input={"region": "eu"},
    )

    assert response.status_code == 201
    body = response.json()
    assert (body["name"], body["cron"], body["timezone"], body["enabled"]) == (
        "default",
        "30 8 * * MON-FRI",
        "Europe/London",
        True,
    )
    assert (body["missed_policy"], body["catchup_window_seconds"]) == ("catch_up", 7200)
    assert body["workflow_id"] == str(alpha.workflow)
    [(temporal_id, definition)] = backend.schedules.items()
    assert temporal_id == f"schedule-{alpha.org}-{alpha.workflow}-default"
    assert str(definition.schedule_id) == body["id"]
    assert definition.trigger_input == {"region": "eu"}
    assert definition.cron == "30 8 * * MON-FRI"
    assert backend.paused[temporal_id] is False


def test_the_created_schedule_can_be_read_and_listed_by_a_viewer(
    client: TestClient, alpha: Tenant
) -> None:
    schedule_id = created_id(client, alpha)
    created_id(client, alpha, name="weekly", cron="0 6 * * 1")

    one = client.get(alpha.url(f"/{schedule_id}"), headers=alpha.viewer_headers)
    listing = client.get(alpha.url(), headers=alpha.viewer_headers)
    filtered = client.get(
        alpha.url(), headers=alpha.viewer_headers, params={"workflow_id": str(uuid.uuid4())}
    )

    assert one.status_code == 200 and one.json()["id"] == schedule_id
    assert sorted(s["name"] for s in listing.json()) == ["default", "weekly"]
    assert filtered.json() == []


def test_viewers_cannot_write_and_nothing_reaches_temporal(
    client: TestClient, alpha: Tenant, backend: FakeScheduleBackend
) -> None:
    schedule_id = created_id(client, alpha)
    before = dict(backend.schedules)
    h = alpha.viewer_headers

    attempts = [
        client.post(
            alpha.url(),
            headers=h,
            json={
                "workflow_id": str(alpha.workflow),
                "cron": "* * * * *",
                "timezone": "UTC",
                "name": "x",
            },
        ),
        client.patch(alpha.url(f"/{schedule_id}"), headers=h, json={"cron": "0 1 * * *"}),
        client.post(alpha.url(f"/{schedule_id}/disable"), headers=h),
        client.post(alpha.url(f"/{schedule_id}/enable"), headers=h),
        client.delete(alpha.url(f"/{schedule_id}"), headers=h),
        client.post(alpha.url(f"/{schedule_id}/run"), headers=h),
    ]

    assert [r.status_code for r in attempts] == [403] * 6
    assert backend.schedules == before
    assert backend.paused[f"schedule-{alpha.org}-{alpha.workflow}-default"] is False


def test_unauthenticated_requests_are_rejected(client: TestClient, alpha: Tenant) -> None:
    assert client.get(alpha.url()).status_code == 401


# --- duplicate prevention --------------------------------------------------------------------


def test_the_same_workflow_and_name_cannot_be_scheduled_twice(
    client: TestClient, alpha: Tenant, backend: FakeScheduleBackend
) -> None:
    created_id(client, alpha)

    duplicate = create(client, alpha, cron="0 10 * * *")
    other_name = create(client, alpha, name="evening", cron="0 18 * * *")

    assert duplicate.status_code == 409
    assert other_name.status_code == 201
    assert len(backend.schedules) == 2
    first = backend.schedules[f"schedule-{alpha.org}-{alpha.workflow}-default"]
    assert first.cron == "0 9 * * *"  # the existing schedule was not overwritten


def test_a_deleted_schedule_name_can_be_used_again(client: TestClient, alpha: Tenant) -> None:
    schedule_id = created_id(client, alpha)
    assert client.delete(alpha.url(f"/{schedule_id}"), headers=alpha.headers).status_code == 204

    again = create(client, alpha)

    assert again.status_code == 201
    assert again.json()["id"] != schedule_id


def test_a_leftover_temporal_schedule_without_a_row_is_adopted_not_duplicated(
    client: TestClient, alpha: Tenant, backend: FakeScheduleBackend
) -> None:
    leftover = ScheduleDefinition(
        organization_id=alpha.org,
        workflow_id=alpha.workflow,
        schedule_id=uuid.uuid4(),
        name="default",
        cron="0 0 * * *",
        timezone="UTC",
    )
    backend.create(leftover)  # e.g. the API died after Temporal accepted the schedule

    response = create(client, alpha, cron="0 9 * * *")

    assert response.status_code == 201
    [definition] = backend.schedules.values()
    assert (definition.cron, str(definition.schedule_id)) == ("0 9 * * *", response.json()["id"])


# --- validation ------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "overrides",
    [
        {"cron": "61 * * * *"},
        {"cron": "* * * *"},
        {"cron": "0 0 30 2 *"},  # never fires
        {"timezone": "Mars/Olympus_Mons"},
        {"name": "Not A Slug"},
        {"missed_policy": "whenever"},
        {"catchup_window_seconds": 0},
    ],
)
def test_invalid_schedules_are_rejected_before_anything_is_created(
    client: TestClient, alpha: Tenant, backend: FakeScheduleBackend, overrides: dict[str, Any]
) -> None:
    response = create(client, alpha, **overrides)

    assert response.status_code == 422
    assert backend.schedules == {}


def test_a_workflow_version_that_fails_validation_cannot_be_scheduled(
    client: TestClient, alpha: Tenant, session: Session, backend: FakeScheduleBackend
) -> None:
    invalid = add_version(session, alpha.org, alpha.workflow, 2, {"nodes": [], "edges": []})

    latest = create(client, alpha)  # latest version (2) is invalid
    pinned_valid = create(client, alpha, version_id=str(alpha.version), name="pinned")
    pinned_invalid = create(client, alpha, version_id=str(invalid), name="bad")

    assert latest.status_code == 422
    assert pinned_valid.status_code == 201
    assert pinned_invalid.status_code == 422
    assert len(backend.schedules) == 1


def test_a_workflow_with_a_granted_tool_node_can_be_scheduled(
    client: TestClient, alpha: Tenant, session: Session, backend: FakeScheduleBackend
) -> None:
    """Regression: scheduling validated without the tool catalogue, so any `action.tool` node
    was refused with UNKNOWN_TOOL even though the normal validate endpoint accepted it."""
    tool_node = {
        "id": "tool",
        "type": "action.tool",
        "category": "action",
        "config": {"tool": "text.transform", "arguments": {"operation": "trim", "text": " hi "}},
        "inputs": [],
        "outputs": [],
        "metadata": {"label": "tool", "description": None, "position": {"x": 0, "y": 0}},
        "execution": {"timeout_seconds": None, "max_attempts": 1, "retry_backoff_seconds": 0},
    }
    definition = {
        **VALID_DEFINITION,
        "nodes": [*VALID_DEFINITION["nodes"], tool_node],
        "edges": [{"id": "e1", "source": "start", "target": "tool", "source_handle": None}],
    }
    version = add_version(session, alpha.org, alpha.workflow, 2, definition)
    session.execute(
        text(
            "insert into organization_tool_grants (organization_id, tool_name, granted_by_id) "
            "values (:o, 'text.transform', (select id from users limit 1))"
        ),
        {"o": alpha.org},
    )
    session.commit()

    response = create(client, alpha, version_id=str(version), name="with-tool")

    assert response.status_code == 201, response.text
    assert len(backend.schedules) == 1


def test_a_workflow_without_versions_or_an_unknown_workflow_cannot_be_scheduled(
    client: TestClient, alpha: Tenant, build: Builder
) -> None:
    empty = build.workflow(alpha.org, build.project(alpha.org))

    no_versions = create(client, alpha, workflow_id=str(empty))
    unknown = create(client, alpha, workflow_id=str(uuid.uuid4()))

    assert no_versions.status_code == 409
    assert unknown.status_code == 404


def test_when_temporal_is_unavailable_the_schedule_is_not_created(
    client: TestClient, alpha: Tenant, backend: FakeScheduleBackend
) -> None:
    backend.fail = True

    response = create(client, alpha)

    assert response.status_code == 503
    backend.fail = False
    assert client.get(alpha.url(), headers=alpha.headers).json() == []
    assert create(client, alpha).status_code == 201  # and the name is free for a retry


# --- update, enable, disable, delete ---------------------------------------------------------


def test_a_schedule_can_be_edited_and_temporal_follows(
    client: TestClient, alpha: Tenant, backend: FakeScheduleBackend
) -> None:
    schedule_id = created_id(client, alpha)

    response = client.patch(
        alpha.url(f"/{schedule_id}"),
        headers=alpha.headers,
        json={"cron": "0 18 * * 5", "timezone": "Asia/Kolkata", "missed_policy": "skip"},
    )

    assert response.status_code == 200
    body = response.json()
    assert (body["cron"], body["timezone"], body["missed_policy"]) == (
        "0 18 * * 5",
        "Asia/Kolkata",
        "skip",
    )
    [definition] = backend.schedules.values()
    assert (definition.cron, definition.timezone, definition.missed_policy.value) == (
        "0 18 * * 5",
        "Asia/Kolkata",
        "skip",
    )
    invalid = client.patch(alpha.url(f"/{schedule_id}"), headers=alpha.headers, json={"cron": "x"})
    assert invalid.status_code == 422
    assert client.get(alpha.url(f"/{schedule_id}"), headers=alpha.headers).json()["cron"] == (
        "0 18 * * 5"
    )


def test_a_schedule_can_be_disabled_and_enabled(
    client: TestClient, alpha: Tenant, backend: FakeScheduleBackend
) -> None:
    schedule_id = created_id(client, alpha)
    temporal_id = f"schedule-{alpha.org}-{alpha.workflow}-default"

    disabled = client.post(alpha.url(f"/{schedule_id}/disable"), headers=alpha.headers)
    assert (disabled.status_code, disabled.json()["enabled"]) == (200, False)
    assert backend.paused[temporal_id] is True

    enabled = client.post(alpha.url(f"/{schedule_id}/enable"), headers=alpha.headers)
    assert (enabled.status_code, enabled.json()["enabled"]) == (200, True)
    assert backend.paused[temporal_id] is False


def test_a_schedule_created_disabled_is_paused_in_temporal(
    client: TestClient, alpha: Tenant, backend: FakeScheduleBackend
) -> None:
    created_id(client, alpha, enabled=False)

    assert list(backend.paused.values()) == [True]


def test_enabling_a_schedule_whose_workflow_became_invalid_is_refused(
    client: TestClient, alpha: Tenant, session: Session, backend: FakeScheduleBackend
) -> None:
    schedule_id = created_id(client, alpha, enabled=False)
    add_version(session, alpha.org, alpha.workflow, 2, {"nodes": [], "edges": []})

    response = client.post(alpha.url(f"/{schedule_id}/enable"), headers=alpha.headers)

    assert response.status_code == 422
    assert list(backend.paused.values()) == [True]


def test_deleting_a_schedule_removes_it_from_temporal_and_from_view(
    client: TestClient, alpha: Tenant, backend: FakeScheduleBackend
) -> None:
    schedule_id = created_id(client, alpha)

    response = client.delete(alpha.url(f"/{schedule_id}"), headers=alpha.headers)

    assert response.status_code == 204
    assert backend.schedules == {}
    assert client.get(alpha.url(f"/{schedule_id}"), headers=alpha.headers).status_code == 404
    assert client.get(alpha.url(), headers=alpha.headers).json() == []
    assert client.delete(alpha.url(f"/{schedule_id}"), headers=alpha.headers).status_code == 404


# --- preview ---------------------------------------------------------------------------------


def test_the_next_runs_are_previewed_server_side_in_utc(client: TestClient, alpha: Tenant) -> None:
    # The test clock reads 2030-01-01 12:00 UTC.
    schedule_id = created_id(client, alpha, cron="0 9 * * *")

    response = client.get(
        alpha.url(f"/{schedule_id}/preview"), headers=alpha.viewer_headers, params={"count": 3}
    )

    assert response.status_code == 200
    assert response.json()["next_runs"] == [
        "2030-01-02T09:00:00Z",
        "2030-01-03T09:00:00Z",
        "2030-01-04T09:00:00Z",
    ]
    assert response.json()["timezone"] == "UTC"


def test_a_candidate_schedule_can_be_previewed_without_creating_it(
    client: TestClient, alpha: Tenant, backend: FakeScheduleBackend
) -> None:
    response = client.post(
        alpha.url("/preview"),
        headers=alpha.viewer_headers,
        json={"cron": "30 2 * * *", "timezone": "America/New_York", "count": 2},
    )

    assert response.status_code == 200
    assert response.json()["next_runs"] == ["2030-01-02T07:30:00Z", "2030-01-03T07:30:00Z"]
    assert backend.schedules == {}
    bad = client.post(
        alpha.url("/preview"),
        headers=alpha.viewer_headers,
        json={"cron": "nope", "timezone": "UTC"},
    )
    assert bad.status_code == 422
    too_many = client.post(
        alpha.url("/preview"),
        headers=alpha.viewer_headers,
        json={"cron": "* * * * *", "timezone": "UTC", "count": 51},
    )
    assert too_many.status_code == 422


# --- manual run and history ------------------------------------------------------------------


def test_run_now_starts_an_execution_through_the_normal_execution_path(
    client: TestClient, alpha: Tenant, dispatcher: FakeDispatcher, session: Session
) -> None:
    schedule_id = created_id(client, alpha, input={"region": "eu"}, enabled=False)

    response = client.post(alpha.url(f"/{schedule_id}/run"), headers=alpha.headers)

    assert response.status_code == 201  # disabled schedules can still be run by hand
    body = response.json()
    assert (body["trigger_type"], body["status"], body["input"]) == (
        "manual",
        "PENDING",
        {"region": "eu"},
    )
    assert body["temporal_workflow_id"] == f"execution-{body['id']}"
    [request] = dispatcher.started
    assert (request.workflow_version_id, request.trigger_input) == (alpha.version, {"region": "eu"})
    linked = session.execute(
        text("select schedule_id from workflow_executions where id = :e"), {"e": body["id"]}
    ).scalar_one()
    assert str(linked) == schedule_id


def seed_runs(session: Session, tenant: Tenant, count: int, error: str | None) -> None:
    session.execute(
        text(
            "insert into workflow_executions (organization_id, workflow_id, workflow_version_id, "
            "trigger_type, temporal_workflow_id, status, error, created_at) "
            "select :o, :w, :v, 'schedule', 'seed-' || gen_random_uuid()::text, 'COMPLETED', "
            "cast(:e as jsonb), clock_timestamp() from generate_series(1, :n)"
        ),
        {"o": tenant.org, "w": tenant.workflow, "v": tenant.version, "n": count, "e": error},
    )


@pytest.mark.usefixtures("real_time_clock")
def test_scheduled_fires_count_against_the_plan_quota_and_run_now_is_refused_at_the_limit(
    client: TestClient, alpha: Tenant, dispatcher: FakeDispatcher, session: Session
) -> None:
    schedule_id = created_id(client, alpha)
    seed_runs(session, alpha, 100, None)  # the free plan allows 100 runs a month

    response = client.post(alpha.url(f"/{schedule_id}/run"), headers=alpha.headers)

    assert response.status_code == 402
    assert response.json()["resource"] == "executions"
    assert dispatcher.started == []


@pytest.mark.usefixtures("real_time_clock")
def test_dropped_scheduled_fires_do_not_use_up_the_quota(
    client: TestClient, alpha: Tenant, dispatcher: FakeDispatcher, session: Session
) -> None:
    schedule_id = created_id(client, alpha)
    seed_runs(session, alpha, 100, json.dumps({"type": "MissedSchedule", "message": "late"}))

    response = client.post(alpha.url(f"/{schedule_id}/run"), headers=alpha.headers)

    assert response.status_code == 201
    assert len(dispatcher.started) == 1


def seed_fire(
    session: Session, tenant: Tenant, schedule_id: str, due: dt.datetime, status: str
) -> uuid.UUID:
    row = session.execute(
        text(
            "insert into workflow_executions (organization_id, workflow_id, workflow_version_id, "
            "trigger_type, temporal_workflow_id, status, schedule_id, scheduled_for, started_at, "
            "finished_at) values (:o, :w, :v, 'schedule', :t, :s, :sc, :d, :d, :d) returning id"
        ),
        {
            "o": tenant.org,
            "w": tenant.workflow,
            "v": tenant.version,
            "t": f"execution-{uuid.uuid4()}",
            "s": status,
            "sc": schedule_id,
            "d": due,
        },
    )
    return cast(uuid.UUID, row.scalar_one())


def test_the_scheduled_execution_history_lists_runs_of_this_schedule_newest_first(
    client: TestClient, alpha: Tenant, session: Session
) -> None:
    schedule_id = created_id(client, alpha)
    other_id = created_id(client, alpha, name="other")
    base = dt.datetime(2030, 1, 1, 9, tzinfo=dt.UTC)
    old = seed_fire(session, alpha, schedule_id, base, "COMPLETED")
    new = seed_fire(session, alpha, schedule_id, base + dt.timedelta(days=1), "FAILED")
    seed_fire(session, alpha, other_id, base, "COMPLETED")

    response = client.get(alpha.url(f"/{schedule_id}/executions"), headers=alpha.viewer_headers)

    assert response.status_code == 200
    runs = response.json()
    assert [r["id"] for r in runs] == [str(new), str(old)]
    assert [(r["trigger_type"], r["status"], r["scheduled_for"]) for r in runs] == [
        ("schedule", "FAILED", "2030-01-02T09:00:00Z"),
        ("schedule", "COMPLETED", "2030-01-01T09:00:00Z"),
    ]
    limited = client.get(
        alpha.url(f"/{schedule_id}/executions"), headers=alpha.viewer_headers, params={"limit": 1}
    )
    assert [r["id"] for r in limited.json()] == [str(new)]


# --- organization isolation ------------------------------------------------------------------


def test_another_organization_cannot_see_or_change_a_schedule(
    client: TestClient, alpha: Tenant, beta: Tenant, backend: FakeScheduleBackend
) -> None:
    schedule_id = created_id(client, alpha)
    h = beta.headers
    path = f"/{schedule_id}"

    responses = [
        client.get(beta.url(path), headers=h),
        client.patch(beta.url(path), json={"cron": "0 1 * * *"}, headers=h),
        client.post(beta.url(f"{path}/disable"), headers=h),
        client.post(beta.url(f"{path}/enable"), headers=h),
        client.post(beta.url(f"{path}/run"), headers=h),
        client.get(beta.url(f"{path}/preview"), headers=h),
        client.get(beta.url(f"{path}/executions"), headers=h),
        client.delete(beta.url(path), headers=h),
    ]

    assert [r.status_code for r in responses] == [404] * 8
    assert client.get(beta.url(), headers=beta.headers).json() == []
    assert len(backend.schedules) == 1


def test_a_member_of_one_organization_cannot_use_anothers_url_or_workflow(
    client: TestClient, alpha: Tenant, beta: Tenant, backend: FakeScheduleBackend
) -> None:
    created_id(client, alpha)

    by_url = client.get(alpha.url(), headers=beta.headers)  # beta is not a member of alpha
    other_workflow = create(client, beta, workflow_id=str(alpha.workflow))

    assert by_url.status_code == 404
    assert other_workflow.status_code == 404
    assert len(backend.schedules) == 1


# --- a failed commit after Temporal changed: Temporal is put back ------------------------------


def fail_next_commit(session: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    """The next commit of the request's session fails (the database dies after Temporal said ok)."""
    real_commit = session.commit

    def boom() -> None:
        monkeypatch.setattr(session, "commit", real_commit)
        raise ConnectionError("the database went away during commit")

    monkeypatch.setattr(session, "commit", boom)


def temporal_id(tenant: Tenant, name: str = "default") -> str:
    return f"schedule-{tenant.org}-{tenant.workflow}-{name}"


def test_a_failed_commit_after_an_update_puts_temporal_back(
    client: TestClient,
    alpha: Tenant,
    backend: FakeScheduleBackend,
    session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    schedule_id = created_id(client, alpha, cron="0 9 * * *")
    fail_next_commit(session, monkeypatch)

    response = client.patch(
        alpha.url(f"/{schedule_id}"), headers=alpha.headers, json={"cron": "0 18 * * *"}
    )
    assert response.status_code == 500  # the catch-all handler (ADR-018) answers, not a raise

    assert backend.schedules[temporal_id(alpha)].cron == "0 9 * * *"
    row = client.get(alpha.url(f"/{schedule_id}"), headers=alpha.headers).json()
    assert row["cron"] == "0 9 * * *"


def test_a_failed_commit_after_disable_unpauses_temporal_again(
    client: TestClient,
    alpha: Tenant,
    backend: FakeScheduleBackend,
    session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    schedule_id = created_id(client, alpha)
    fail_next_commit(session, monkeypatch)

    response = client.post(alpha.url(f"/{schedule_id}/disable"), headers=alpha.headers)
    assert response.status_code == 500  # the catch-all handler (ADR-018) answers, not a raise

    assert backend.paused[temporal_id(alpha)] is False
    assert client.get(alpha.url(f"/{schedule_id}"), headers=alpha.headers).json()["enabled"]


def test_a_failed_commit_after_enable_pauses_temporal_again(
    client: TestClient,
    alpha: Tenant,
    backend: FakeScheduleBackend,
    session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    schedule_id = created_id(client, alpha, enabled=False)
    fail_next_commit(session, monkeypatch)

    response = client.post(alpha.url(f"/{schedule_id}/enable"), headers=alpha.headers)
    assert response.status_code == 500  # the catch-all handler (ADR-018) answers, not a raise

    assert backend.paused[temporal_id(alpha)] is True
    assert not client.get(alpha.url(f"/{schedule_id}"), headers=alpha.headers).json()["enabled"]


def test_a_failed_commit_after_delete_brings_the_temporal_schedule_back(
    client: TestClient,
    alpha: Tenant,
    backend: FakeScheduleBackend,
    session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    schedule_id = created_id(client, alpha, cron="0 9 * * *", enabled=False)
    fail_next_commit(session, monkeypatch)

    response = client.delete(alpha.url(f"/{schedule_id}"), headers=alpha.headers)
    assert response.status_code == 500  # the catch-all handler (ADR-018) answers, not a raise

    restored = backend.schedules[temporal_id(alpha)]  # not a deleted Temporal schedule + live row
    assert (restored.cron, backend.paused[temporal_id(alpha)]) == ("0 9 * * *", True)
    assert client.get(alpha.url(f"/{schedule_id}"), headers=alpha.headers).status_code == 200


def test_updating_a_schedule_locks_its_row(
    client: TestClient, alpha: Tenant, session: Session
) -> None:
    schedule_id = created_id(client, alpha)
    statements: list[str] = []

    def record(
        conn: Any,  # noqa: ANN401
        cursor: Any,  # noqa: ANN401
        statement: str,
        parameters: Any,  # noqa: ANN401
        context: Any,  # noqa: ANN401
        executemany: bool,
    ) -> None:
        statements.append(statement)

    engine = session.get_bind().engine
    event.listen(engine, "before_cursor_execute", record)
    try:
        response = client.patch(
            alpha.url(f"/{schedule_id}"), headers=alpha.headers, json={"cron": "0 18 * * *"}
        )
    finally:
        event.remove(engine, "before_cursor_execute", record)

    assert response.status_code == 200
    assert any("FROM workflow_schedules" in s and "FOR UPDATE" in s for s in statements)


# --- drift between the database and Temporal ------------------------------------------------


def test_reconcile_recreates_a_schedule_that_is_missing_in_temporal(
    client: TestClient, alpha: Tenant, backend: FakeScheduleBackend
) -> None:
    schedule_id = created_id(client, alpha, cron="0 9 * * *")
    del backend.schedules[temporal_id(alpha)]  # lost on the Temporal side

    report = reconcile(client, alpha, repair=True)

    assert [(d["kind"], d["repaired"]) for d in report] == [("missing_in_temporal", True)]
    assert report[0]["temporal_schedule_id"] == temporal_id(alpha)
    assert report[0]["schedule_id"] == schedule_id
    assert backend.schedules[temporal_id(alpha)].cron == "0 9 * * *"
    assert reconcile(client, alpha, repair=True) == []  # nothing left to repair


def test_reconcile_reports_without_changing_anything_when_not_asked_to_repair(
    client: TestClient, alpha: Tenant, backend: FakeScheduleBackend
) -> None:
    created_id(client, alpha)
    del backend.schedules[temporal_id(alpha)]

    report = reconcile(client, alpha, repair=False)

    assert [(d["kind"], d["repaired"]) for d in report] == [("missing_in_temporal", False)]
    assert backend.schedules == {}


def test_reconcile_repairs_a_schedule_that_differs_from_the_database(
    client: TestClient, alpha: Tenant, backend: FakeScheduleBackend
) -> None:
    created_id(client, alpha, cron="0 9 * * *")
    key = temporal_id(alpha)
    backend.schedules[key] = backend.schedules[key].model_copy(update={"cron": "5 5 * * *"})
    backend.paused[key] = True  # also paused although the row is enabled

    report = reconcile(client, alpha, repair=True)

    assert [(d["kind"], d["repaired"]) for d in report] == [("differs", True)]
    assert backend.schedules[key].cron == "0 9 * * *"
    assert backend.paused[key] is False


def test_reconcile_removes_an_orphan_temporal_schedule_but_only_of_this_organization(
    client: TestClient,
    alpha: Tenant,
    beta: Tenant,
    backend: FakeScheduleBackend,
) -> None:
    schedule_id = created_id(client, alpha)
    client.delete(alpha.url(f"/{schedule_id}"), headers=alpha.headers)
    # The delete reached the database but Temporal still has it; beta's schedule is not alpha's.
    orphan = backend_definition(alpha, name="orphan")
    backend.create(orphan)
    foreign = backend_definition(beta, name="theirs")
    backend.create(foreign)

    report = reconcile(client, alpha, repair=True)

    assert [(d["kind"], d["repaired"]) for d in report] == [("orphan_in_temporal", True)]
    assert report[0]["schedule_id"] is None
    assert orphan.temporal_schedule_id not in backend.schedules
    assert foreign.temporal_schedule_id in backend.schedules


def backend_definition(tenant: Tenant, name: str) -> ScheduleDefinition:
    return ScheduleDefinition(
        organization_id=tenant.org,
        workflow_id=tenant.workflow,
        schedule_id=uuid.uuid4(),
        name=name,
        cron="0 9 * * *",
        timezone="UTC",
    )


def reconcile(
    client: TestClient, tenant: Tenant, *, repair: bool, headers: dict[str, str] | None = None
) -> list[dict[str, Any]]:
    response = client.post(
        tenant.url("/reconcile"), headers=headers or tenant.headers, params={"repair": repair}
    )
    assert response.status_code == 200, response.text
    return cast("list[dict[str, Any]]", response.json()["drift"])


# --- daylight saving in the preview, lateness grace --------------------------------------------


def preview(client: TestClient, tenant: Tenant, cron: str, timezone: str, count: int) -> Any:  # noqa: ANN401
    response = client.post(
        tenant.url("/preview"),
        headers=tenant.viewer_headers,
        json={"cron": cron, "timezone": timezone, "count": count},
    )
    assert response.status_code == 200, response.text
    return response.json()


def test_the_preview_says_how_daylight_saving_treats_the_schedule(
    client: TestClient, alpha: Tenant
) -> None:
    # The test clock reads 2030-01-01. New York springs forward on 2030-03-10 and falls back on
    # 2030-11-03.
    spring = preview(client, alpha, "30 2 * 3 *", "America/New_York", 20)
    fall = preview(client, alpha, "30 1 * 11 *", "America/New_York", 6)
    plain = preview(client, alpha, "30 2 * 3 *", "UTC", 5)

    assert any(
        "2030-03-10 02:30" in n and "does not exist" in n and "skipped" in n
        for n in spring["notes"]
    )
    assert any("2030-11-03 01:30" in n and "twice" in n and "both" in n for n in fall["notes"])
    assert plain["notes"] == []
    for body in (spring, fall, plain):
        assert "skipped" in body["dst_policy"]
        assert "both instants" in body["dst_policy"]


def test_the_schedule_engine_gets_the_configured_lateness_grace(
    client: TestClient,
    alpha: Tenant,
    backend: FakeScheduleBackend,
    api_settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    created_id(client, alpha, name="default-grace")
    monkeypatch.setattr(api_settings, "schedule_late_grace_seconds", 900)
    created_id(client, alpha, name="configured")

    graces = {d.name: d.late_grace_seconds for d in backend.schedules.values()}
    assert graces == {"default-grace": 300, "configured": 900}


def test_a_viewer_cannot_reconcile(client: TestClient, alpha: Tenant) -> None:
    response = client.post(alpha.url("/reconcile"), headers=alpha.viewer_headers)

    assert response.status_code == 403
