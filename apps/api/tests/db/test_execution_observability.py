"""ADR-016 seams: history/query API, redaction in responses, SSE updates, usage/cost/trace ids.

Temporal is replaced by a recording dispatcher; the worker's own event emission is covered by the
worker's persistence tests, so these tests write the rows a worker would write with plain SQL.
"""

import asyncio
import contextlib
import datetime as dt
import json
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, cast

import pytest
from db_support import Builder, FakeClock
from fastapi import FastAPI
from fastapi.testclient import TestClient
from integration_helpers import Org, make_org
from sqlalchemy import text
from sqlalchemy.orm import Session

from agentflow_execution import ExecutionRequest
from app.api.dependencies import (
    get_execution_dispatcher,
    get_settings,
    get_stream_session_factory,
    get_stream_sleep,
)
from app.core.config import Settings

TRACE = "0af7651916cd43dd8448eb211c80319c"
T0 = dt.datetime(2030, 1, 1, 12, 0, tzinfo=dt.UTC)


@dataclass
class RecordingDispatcher:
    started: list[ExecutionRequest] = field(default_factory=list)

    def start(self, request: ExecutionRequest) -> None:
        self.started.append(request)

    def cancel(self, workflow_id: str) -> bool:
        return True


@pytest.fixture
def dispatcher(client: TestClient) -> RecordingDispatcher:
    fake = RecordingDispatcher()
    cast(FastAPI, client.app).dependency_overrides[get_execution_dispatcher] = lambda: fake
    return fake


@pytest.fixture
def org_b(client: TestClient, build: Builder) -> Org:
    return make_org(client, build, "b")


@dataclass
class Fixture:
    org: Org
    workflow: uuid.UUID
    version: uuid.UUID

    def base(self) -> str:
        return f"/organizations/{self.org.id}/executions"


def make_fixture(build: Builder, org: Org) -> Fixture:
    workflow = build.workflow(org.id, build.project(org.id))
    return Fixture(org, workflow, build.version(org.id, workflow))


@pytest.fixture
def alpha(build: Builder, build_org: Org) -> Fixture:
    return make_fixture(build, build_org)


@pytest.fixture
def beta(build: Builder, org_b: Org) -> Fixture:
    return make_fixture(build, org_b)


def new_execution(
    session: Session,
    fx: Fixture,
    *,
    status: str = "COMPLETED",
    started: dt.datetime | None = T0,
    seconds: float | None = 2.5,
    error: dict[str, Any] | None = None,
    trace_id: str | None = TRACE,
    created_offset: int = 0,
) -> uuid.UUID:
    execution_id = uuid.uuid4()
    finished = started + dt.timedelta(seconds=seconds) if started and seconds is not None else None
    session.execute(
        text(
            "insert into workflow_executions (id, organization_id, workflow_id, "
            "workflow_version_id, trigger_type, temporal_workflow_id, status, error, started_at, "
            "finished_at, trace_id, created_at) values (:id, :o, :w, :v, 'manual', :t, :s, "
            "cast(:err as jsonb), :st, :fin, :trace, :c)"
        ),
        {
            "id": execution_id,
            "o": fx.org.id,
            "w": fx.workflow,
            "v": fx.version,
            "t": f"execution-{execution_id}",
            "s": status,
            "err": json.dumps(error) if error else None,
            "st": started,
            "fin": finished,
            "trace": trace_id,
            "c": T0 + dt.timedelta(minutes=created_offset),
        },
    )
    return execution_id


def new_step(
    session: Session,
    fx: Fixture,
    execution_id: uuid.UUID,
    node_id: str,
    attempt: int,
    status: str,
    *,
    seconds: float | None = 1.0,
    offset: float = 0.0,
    error: dict[str, Any] | None = None,
    details: dict[str, Any] | None = None,
    output: dict[str, Any] | None = None,
) -> None:
    started = T0 + dt.timedelta(seconds=offset)
    session.execute(
        text(
            "insert into execution_steps (organization_id, execution_id, node_id, attempt, "
            "status, error, details, output, started_at, finished_at, created_at) values "
            "(:o, :e, :n, :a, :s, cast(:err as jsonb), cast(:d as jsonb), cast(:out as jsonb), "
            ":st, :fin, :st)"
        ),
        {
            "o": fx.org.id,
            "e": execution_id,
            "n": node_id,
            "a": attempt,
            "s": status,
            "err": json.dumps(error) if error else None,
            "d": json.dumps(details) if details else None,
            "out": json.dumps(output) if output else None,
            "st": started,
            "fin": started + dt.timedelta(seconds=seconds) if seconds is not None else None,
        },
    )


def new_event(
    session: Session,
    fx: Fixture,
    execution_id: uuid.UUID,
    message: str,
    *,
    kind: str = "log",
    level: str = "info",
    node_id: str | None = None,
    attempt: int | None = None,
    data: dict[str, Any] | None = None,
    trace_id: str | None = TRACE,
) -> None:
    session.execute(
        text(
            "insert into execution_events (organization_id, execution_id, node_id, attempt, kind, "
            "level, message, data, trace_id) values (:o, :e, :n, :a, :k, :l, :m, "
            "cast(:d as jsonb), :t)"
        ),
        {
            "o": fx.org.id,
            "e": execution_id,
            "n": node_id,
            "a": attempt,
            "k": kind,
            "l": level,
            "m": message,
            "d": json.dumps(data or {}),
            "t": trace_id,
        },
    )


def get(client: TestClient, fx: Fixture, path: str, role: str = "viewer", **params: Any) -> Any:  # noqa: ANN401
    return client.get(f"{fx.base()}{path}", headers=fx.org.headers[role], params=params)


# --- seam 1: history and query API ---------------------------------------------------------------


def test_history_is_listed_newest_first_and_paginated_by_cursor(
    client: TestClient, session: Session, alpha: Fixture
) -> None:
    ids = [new_execution(session, alpha, created_offset=i) for i in range(5)]

    first = get(client, alpha, "", limit=2).json()
    second = get(client, alpha, "", limit=2, cursor=first["next_cursor"]).json()
    third = get(client, alpha, "", limit=2, cursor=second["next_cursor"]).json()

    seen = [item["id"] for page in (first, second, third) for item in page["items"]]
    assert seen == [str(i) for i in reversed(ids)]
    assert [len(p["items"]) for p in (first, second, third)] == [2, 2, 1]
    assert third["next_cursor"] is None


def test_history_can_be_filtered_by_status_and_workflow(
    client: TestClient, session: Session, alpha: Fixture, build: Builder
) -> None:
    done = new_execution(session, alpha, status="COMPLETED")
    failed = new_execution(session, alpha, status="FAILED", created_offset=1)
    other = build.workflow(alpha.org.id, build.project(alpha.org.id, "p2"), "w2")
    build.version(alpha.org.id, other)

    by_status = get(client, alpha, "", status="FAILED").json()["items"]
    by_workflow = get(client, alpha, "", workflow_id=str(other)).json()["items"]

    assert [i["id"] for i in by_status] == [str(failed)]
    assert by_workflow == []
    assert str(done) not in [i["id"] for i in by_status]


def test_a_bad_cursor_or_limit_is_a_client_error(client: TestClient, alpha: Fixture) -> None:
    assert get(client, alpha, "", cursor="not-a-cursor").status_code == 422
    assert get(client, alpha, "", limit=0).status_code == 422
    assert get(client, alpha, "", limit=1000).status_code == 422


def test_an_execution_reports_durations_failure_reason_and_retry_history(
    client: TestClient, session: Session, alpha: Fixture
) -> None:
    execution = new_execution(
        session,
        alpha,
        status="FAILED",
        seconds=5.0,
        error={"type": "ActivityFailed", "message": "ConnectionError: upstream down"},
    )
    new_step(session, alpha, execution, "start", 1, "COMPLETED", seconds=0.5)
    new_step(
        session, alpha, execution, "fetch", 1, "FAILED", offset=1, seconds=1.5,
        error={"type": "ActivityFailed", "message": "ConnectionError: upstream down"},
    )  # fmt: skip
    new_step(
        session, alpha, execution, "fetch", 2, "FAILED", offset=3, seconds=2.0,
        error={"type": "ActivityFailed", "message": "ConnectionError: upstream down"},
    )  # fmt: skip
    new_step(session, alpha, execution, "later", 1, "SKIPPED", seconds=None, offset=5)

    body = get(client, alpha, f"/{execution}").json()

    assert body["duration_ms"] == 5000
    assert body["failure_reason"] == "ConnectionError: upstream down"
    steps = {(s["node_id"], s["attempt"]): s for s in body["steps"]}
    assert steps[("start", 1)]["duration_ms"] == 500
    assert steps[("fetch", 1)]["duration_ms"] == 1500
    assert steps[("fetch", 2)]["duration_ms"] == 2000
    assert steps[("fetch", 2)]["failure_reason"] == "ConnectionError: upstream down"
    assert steps[("later", 1)]["duration_ms"] is None
    assert steps[("start", 1)]["failure_reason"] is None

    attempts = get(client, alpha, f"/{execution}/steps", node_id="fetch").json()
    assert [(s["attempt"], s["status"]) for s in attempts["items"]] == [
        (1, "FAILED"),
        (2, "FAILED"),
    ]


def test_a_running_execution_has_no_duration_yet(
    client: TestClient, session: Session, alpha: Fixture
) -> None:
    execution = new_execution(session, alpha, status="RUNNING", seconds=None)

    body = get(client, alpha, f"/{execution}").json()

    assert body["duration_ms"] is None and body["failure_reason"] is None


def test_steps_are_paginated(client: TestClient, session: Session, alpha: Fixture) -> None:
    execution = new_execution(session, alpha)
    for i in range(5):
        new_step(session, alpha, execution, f"n{i}", 1, "COMPLETED", offset=i)

    page1 = get(client, alpha, f"/{execution}/steps", limit=2).json()
    page2 = get(client, alpha, f"/{execution}/steps", limit=2, cursor=page1["next_cursor"]).json()
    page3 = get(client, alpha, f"/{execution}/steps", limit=2, cursor=page2["next_cursor"]).json()

    nodes = [s["node_id"] for p in (page1, page2, page3) for s in p["items"]]
    assert nodes == ["n0", "n1", "n2", "n3", "n4"]
    assert page3["next_cursor"] is None


def test_logs_are_correlated_with_the_execution_and_step_and_paginated(
    client: TestClient, session: Session, alpha: Fixture
) -> None:
    execution = new_execution(session, alpha)
    other = new_execution(session, alpha)
    new_event(session, alpha, other, "belongs to another execution")
    for i in range(5):
        new_event(
            session, alpha, execution, f"line {i}", node_id="fetch" if i % 2 else None,
            attempt=1 if i % 2 else None, level="error" if i == 3 else "info",
        )  # fmt: skip

    page1 = get(client, alpha, f"/{execution}/logs", limit=3).json()
    page2 = get(client, alpha, f"/{execution}/logs", limit=3, cursor=page1["next_cursor"]).json()

    messages = [e["message"] for e in page1["items"] + page2["items"]]
    assert messages == [f"line {i}" for i in range(5)]
    assert page2["next_cursor"] is None
    first = page1["items"][1]
    assert (first["execution_id"], first["node_id"], first["attempt"], first["trace_id"]) == (
        str(execution),
        "fetch",
        1,
        TRACE,
    )
    errors = get(client, alpha, f"/{execution}/logs", level="error").json()["items"]
    assert [e["message"] for e in errors] == ["line 3"]
    by_node = get(client, alpha, f"/{execution}/logs", node_id="fetch").json()["items"]
    assert [e["message"] for e in by_node] == ["line 1", "line 3"]


def test_another_organizations_history_is_invisible_everywhere(
    client: TestClient, session: Session, alpha: Fixture, beta: Fixture
) -> None:
    foreign = new_execution(session, beta)
    new_step(session, beta, foreign, "n", 1, "COMPLETED")
    new_event(session, beta, foreign, "secret plans")
    mine = new_execution(session, alpha)

    own_org = [
        client.get(f"{alpha.base()}/{foreign}{suffix}", headers=alpha.org.headers["owner"])
        for suffix in ("", "/steps", "/logs", "/stream")
    ]
    own_org.append(
        client.post(f"{alpha.base()}/{foreign}/stream-token", headers=alpha.org.headers["owner"])
    )
    their_org = client.get(f"{beta.base()}/{foreign}", headers=alpha.org.headers["owner"])
    listing = get(client, alpha, "").json()["items"]

    assert [r.status_code for r in own_org] == [404] * 5
    assert their_org.status_code == 404
    assert [i["id"] for i in listing] == [str(mine)]


def test_history_endpoints_require_authentication(client: TestClient, alpha: Fixture) -> None:
    for suffix in ("", f"/{uuid.uuid4()}", f"/{uuid.uuid4()}/steps", f"/{uuid.uuid4()}/logs"):
        assert client.get(f"{alpha.base()}{suffix}").status_code == 401


# --- seam 2: redaction in API responses ----------------------------------------------------------


def test_secrets_are_redacted_from_every_response(
    client: TestClient, session: Session, alpha: Fixture
) -> None:
    leaky_error = {
        "type": "ActivityFailed",
        "message": "401 from https://u:pa55word@api.example/x?access_token=tok123",
        "password": "hunter2",
    }
    execution = new_execution(session, alpha, status="FAILED", error=leaky_error)
    new_step(
        session, alpha, execution, "send", 1, "FAILED", error=leaky_error,
        details={"api_key": "sk-live-ABCDEFGH12345", "prompt_tokens": 3},
        output={"headers": {"Authorization": "Bearer abc.def"}, "ok": True},
    )  # fmt: skip
    new_event(
        session, alpha, execution, "sent with Bearer abcDEF123",
        data={"refresh_token": "r-1", "body": "dear customer", "status": "FAILED"},
    )  # fmt: skip

    bodies = [
        get(client, alpha, f"/{execution}").text,
        get(client, alpha, "").text,
        get(client, alpha, f"/{execution}/steps").text,
        get(client, alpha, f"/{execution}/logs").text,
    ]

    blob = " ".join(bodies)
    for leaked in (
        "pa55word", "tok123", "hunter2", "sk-live", "Bearer abc", "abcDEF123", "r-1\"",
        "dear customer",
    ):  # fmt: skip
        assert leaked not in blob, leaked
    assert "[REDACTED]" in blob
    assert '"ok":true' in get(client, alpha, f"/{execution}/steps").text.replace(" ", "")


# --- seam 4: usage, cost and trace ids -----------------------------------------------------------


def agent_details(
    prompt: int, completion: int, cost: str | None, *ids: str, calls: int = 1
) -> dict[str, Any]:
    return {
        "llm_calls": calls,
        "prompt_tokens": prompt,
        "completion_tokens": completion,
        "estimated_cost_usd": cost,
        "llm_correlation_ids": list(ids),
        "trace_id": TRACE,
    }


def test_token_usage_and_estimated_cost_are_aggregated_per_step_and_execution(
    client: TestClient, session: Session, alpha: Fixture
) -> None:
    execution = new_execution(session, alpha)
    new_step(session, alpha, execution, "start", 1, "COMPLETED")
    new_step(
        session, alpha, execution, "a1", 1, "COMPLETED",
        details=agent_details(10, 4, "0.0020", f"{TRACE}:1", calls=2),
    )  # fmt: skip
    new_step(
        session, alpha, execution, "a2", 1, "COMPLETED",
        details=agent_details(20, 6, "0.0015", f"{TRACE}:1"),
    )  # fmt: skip

    body = get(client, alpha, f"/{execution}").json()

    assert body["usage"] == {
        "llm_calls": 3,
        "prompt_tokens": 30,
        "completion_tokens": 10,
        "total_tokens": 40,
        "estimated_cost_usd": "0.0035",
        "cost_complete": True,
    }
    steps = {s["node_id"]: s for s in body["steps"]}
    assert steps["a1"]["usage"]["total_tokens"] == 14
    assert steps["a1"]["usage"]["estimated_cost_usd"] == "0.0020"
    assert steps["a1"]["llm_correlation_ids"] == [f"{TRACE}:1"]
    assert steps["a1"]["trace_id"] == TRACE
    assert steps["start"]["usage"] is None


def test_failed_and_retried_attempts_count_toward_the_totals(
    client: TestClient, session: Session, alpha: Fixture
) -> None:
    execution = new_execution(session, alpha)
    new_step(
        session, alpha, execution, "a", 1, "FAILED", error={"message": "tool denied"},
        details=agent_details(10, 4, "0.0010", f"{TRACE}:1"),
    )  # fmt: skip
    new_step(
        session, alpha, execution, "a", 2, "COMPLETED", offset=5,
        details=agent_details(20, 6, "0.0020", f"{TRACE}:1"),
    )  # fmt: skip

    body = get(client, alpha, f"/{execution}").json()

    assert body["usage"]["total_tokens"] == 40
    assert body["usage"]["estimated_cost_usd"] == "0.0030"
    assert body["usage"]["llm_calls"] == 2


def test_malformed_stored_usage_does_not_break_the_execution_views(
    client: TestClient, session: Session, alpha: Fixture
) -> None:
    execution = new_execution(session, alpha)
    new_step(
        session, alpha, execution, "a", 1, "COMPLETED",
        details={"prompt_tokens": "12.5", "completion_tokens": {"x": 1}, "llm_calls": "n/a"},
    )  # fmt: skip
    new_step(session, alpha, execution, "b", 1, "COMPLETED", details=agent_details(3, 1, "0.1"))

    detail = get(client, alpha, f"/{execution}")
    listing = get(client, alpha, "")

    assert detail.status_code == 200, detail.text
    assert detail.json()["usage"]["total_tokens"] == 12 + 4
    assert listing.status_code == 200, listing.text


def test_cost_is_reported_as_incomplete_when_a_price_is_unknown(
    client: TestClient, session: Session, alpha: Fixture
) -> None:
    execution = new_execution(session, alpha)
    new_step(session, alpha, execution, "a", 1, "COMPLETED", details=agent_details(5, 1, "0.001"))
    new_step(session, alpha, execution, "b", 1, "COMPLETED", details=agent_details(7, 2, None))

    usage = get(client, alpha, f"/{execution}").json()["usage"]

    assert usage["total_tokens"] == 15
    assert usage["estimated_cost_usd"] == "0.001"
    assert usage["cost_complete"] is False


def test_an_execution_without_agent_steps_has_zero_usage(
    client: TestClient, session: Session, alpha: Fixture
) -> None:
    execution = new_execution(session, alpha)
    new_step(session, alpha, execution, "start", 1, "COMPLETED")

    usage = get(client, alpha, f"/{execution}").json()["usage"]

    assert usage["total_tokens"] == 0 and usage["estimated_cost_usd"] == "0"
    assert usage["cost_complete"] is True


def test_the_trace_id_follows_the_request_into_the_execution_and_the_workflow(
    client: TestClient, alpha: Fixture, dispatcher: RecordingDispatcher, session: Session
) -> None:
    response = client.post(
        alpha.base(),
        headers={**alpha.org.headers["editor"], "X-Trace-Id": TRACE},
        json={"workflow_id": str(alpha.workflow)},
    )

    assert response.status_code == 201
    body = response.json()
    assert response.headers["X-Trace-Id"] == TRACE
    assert body["trace_id"] == TRACE
    assert dispatcher.started[0].trace_id == TRACE
    audit = session.execute(
        text("select details from audit_logs where action = 'execution.started'")
    ).scalar_one()
    assert audit["trace_id"] == TRACE
    fetched = get(client, alpha, f"/{body['id']}")
    assert fetched.json()["trace_id"] == TRACE
    assert len(fetched.headers["X-Trace-Id"]) == 32  # a read has its own trace id


def test_a_trace_id_is_generated_when_the_client_sends_none_or_a_malformed_one(
    client: TestClient, alpha: Fixture, dispatcher: RecordingDispatcher
) -> None:
    plain = client.post(
        alpha.base(), headers=alpha.org.headers["editor"], json={"workflow_id": str(alpha.workflow)}
    )
    malformed = client.post(
        alpha.base(),
        headers={**alpha.org.headers["editor"], "X-Trace-Id": "x; drop table"},
        json={"workflow_id": str(alpha.workflow)},
    )

    for response in (plain, malformed):
        trace = response.json()["trace_id"]
        assert len(trace) == 32 and set(trace) <= set("0123456789abcdef")
        assert response.headers["X-Trace-Id"] == trace
    assert plain.json()["trace_id"] != malformed.json()["trace_id"]
    assert [r.trace_id for r in dispatcher.started] == [
        plain.json()["trace_id"],
        malformed.json()["trace_id"],
    ]


# --- seam 3: real-time updates over SSE ----------------------------------------------------------


def frames(response: Any) -> list[dict[str, Any]]:  # noqa: ANN401
    """Parse an SSE body into {event, id, data} dicts (comments are skipped)."""
    out: list[dict[str, Any]] = []
    current: dict[str, Any] = {}
    for line in response.iter_lines():
        if line == "":
            if current:
                out.append(current)
            current = {}
        elif line.startswith(":"):
            continue
        else:
            field_name, _, value = line.partition(": ")
            current[field_name] = json.loads(value) if field_name == "data" else value
    return out


@pytest.fixture
def ticks(client: TestClient, session: Session) -> list[Callable[[], None]]:
    """The stream sleeps between polls; each sleep runs the next scripted step of the 'worker'."""
    script: list[Callable[[], None]] = []

    async def sleep(seconds: float) -> None:
        if script:
            await asyncio.to_thread(script.pop(0))

    app = cast(FastAPI, client.app)
    app.dependency_overrides[get_stream_sleep] = lambda: sleep
    app.dependency_overrides[get_stream_session_factory] = lambda: lambda: contextlib.nullcontext(
        session
    )
    return script


def stream_token(
    client: TestClient, fx: Fixture, execution: uuid.UUID, role: str = "viewer"
) -> str:
    response = client.post(f"{fx.base()}/{execution}/stream-token", headers=fx.org.headers[role])
    assert response.status_code == 200, response.text
    token = response.json()["token"]
    assert isinstance(token, str)
    return token


def set_status(session: Session, execution: uuid.UUID, status: str) -> None:
    session.execute(
        text(
            "update workflow_executions set status = cast(:s as text), "
            "started_at = coalesce(started_at, now()), finished_at = case when "
            "cast(:s as text) in ('COMPLETED','FAILED','CANCELLED') then now() end where id = :e"
        ),
        {"s": status, "e": execution},
    )


def test_status_changes_are_pushed_to_an_authorized_client_as_the_execution_runs(
    client: TestClient, session: Session, alpha: Fixture, ticks: list[Callable[[], None]]
) -> None:
    execution = new_execution(session, alpha, status="PENDING", started=None, seconds=None)
    token = stream_token(client, alpha, execution)

    def started() -> None:
        set_status(session, execution, "RUNNING")
        new_event(session, alpha, execution, "execution started", kind="execution.status",
                  data={"status": "RUNNING"})  # fmt: skip

    def step_done() -> None:
        new_event(session, alpha, execution, "step a completed", kind="step.status",
                  node_id="a", attempt=1, data={"status": "COMPLETED"})  # fmt: skip

    def finished() -> None:
        set_status(session, execution, "COMPLETED")
        new_event(session, alpha, execution, "execution completed", kind="execution.status",
                  data={"status": "COMPLETED"})  # fmt: skip

    ticks.extend([started, step_done, finished])

    with client.stream(
        "GET", f"{alpha.base()}/{execution}/stream", params={"stream_token": token}
    ) as r:
        assert r.status_code == 200
        assert r.headers["content-type"].startswith("text/event-stream")
        received = frames(r)

    kinds = [(f["event"], f["data"].get("status")) for f in received]
    assert kinds == [
        ("execution.status", "RUNNING"),
        ("step.status", "COMPLETED"),
        ("execution.status", "COMPLETED"),
        ("end", "COMPLETED"),
    ]
    ids = [int(f["id"]) for f in received if "id" in f]
    assert ids == sorted(ids) and len(set(ids)) == len(ids)
    assert received[1]["data"]["node_id"] == "a"
    assert received[1]["data"]["trace_id"] == TRACE


def test_a_reconnecting_client_resumes_after_the_last_event_id(
    client: TestClient, session: Session, alpha: Fixture, ticks: list[Callable[[], None]]
) -> None:
    execution = new_execution(session, alpha, status="COMPLETED")
    for i in range(3):
        new_event(session, alpha, execution, f"e{i}", kind="execution.status",
                  data={"status": "RUNNING"})  # fmt: skip
    token = stream_token(client, alpha, execution)
    url = f"{alpha.base()}/{execution}/stream"
    with client.stream("GET", url, params={"stream_token": token}) as r:
        everything = frames(r)
    resume_from = everything[0]["id"]

    with client.stream(
        "GET",
        url,
        params={"stream_token": stream_token(client, alpha, execution)},  # tokens are single use
        headers={"Last-Event-ID": resume_from},
    ) as r:
        resumed = frames(r)

    assert [f["data"].get("message") for f in everything if f["event"] != "end"] == [
        "e0",
        "e1",
        "e2",
    ]
    assert [f["data"].get("message") for f in resumed if f["event"] != "end"] == ["e1", "e2"]


def test_the_stream_redacts_secrets(
    client: TestClient, session: Session, alpha: Fixture, ticks: list[Callable[[], None]]
) -> None:
    execution = new_execution(session, alpha)
    new_event(session, alpha, execution, "auth Bearer abcDEF123", kind="log",
              data={"password": "hunter2"})  # fmt: skip
    token = stream_token(client, alpha, execution)

    with client.stream(
        "GET", f"{alpha.base()}/{execution}/stream", params={"stream_token": token}
    ) as r:
        body = "".join(r.iter_text())

    assert "abcDEF123" not in body and "hunter2" not in body and "[REDACTED]" in body


def test_a_stream_needs_a_valid_short_lived_token_for_this_execution_and_member(
    client: TestClient,
    session: Session,
    alpha: Fixture,
    beta: Fixture,
    clock: FakeClock,
    ticks: list[Callable[[], None]],
) -> None:
    execution = new_execution(session, alpha)
    other = new_execution(session, alpha)
    foreign = new_execution(session, beta)
    url = f"{alpha.base()}/{execution}/stream"
    token = stream_token(client, alpha, execution)

    no_token = client.get(url)
    garbage = client.get(url, params={"stream_token": "nope"})
    access_token = alpha.org.headers["viewer"]["Authorization"].removeprefix("Bearer ")
    wrong_kind = client.get(url, params={"stream_token": access_token})
    wrong_execution = client.get(f"{alpha.base()}/{other}/stream", params={"stream_token": token})
    foreign_token = stream_token(client, beta, foreign, role="viewer")
    wrong_org = client.get(url, params={"stream_token": foreign_token})
    cross_org_path = client.get(f"{beta.base()}/{foreign}/stream", params={"stream_token": token})
    clock.advance(seconds=61)
    expired = client.get(url, params={"stream_token": token})

    assert no_token.status_code == 401
    assert garbage.status_code == 401
    assert wrong_kind.status_code == 401
    assert wrong_execution.status_code in (401, 404)
    assert wrong_org.status_code in (401, 404)
    assert cross_org_path.status_code in (401, 404)
    assert expired.status_code == 401


def test_tokens_are_not_issued_for_other_organizations_and_stop_working_when_membership_ends(
    client: TestClient,
    session: Session,
    alpha: Fixture,
    beta: Fixture,
    ticks: list[Callable[[], None]],
) -> None:
    execution = new_execution(session, alpha)
    foreign = new_execution(session, beta)
    token = stream_token(client, alpha, execution)
    session.execute(
        text("delete from organization_members where user_id = :u and organization_id = :o"),
        {"u": alpha.org.user_ids["viewer"], "o": alpha.org.id},
    )

    refused = client.post(
        f"{alpha.base()}/{foreign}/stream-token", headers=alpha.org.headers["viewer"]
    )
    removed = client.get(f"{alpha.base()}/{execution}/stream", params={"stream_token": token})

    assert refused.status_code == 404
    assert removed.status_code == 404


def test_the_stream_can_also_be_opened_with_a_bearer_token_for_non_browser_clients(
    client: TestClient, session: Session, alpha: Fixture, ticks: list[Callable[[], None]]
) -> None:
    execution = new_execution(session, alpha)
    new_event(session, alpha, execution, "hello", kind="log")

    with client.stream(
        "GET", f"{alpha.base()}/{execution}/stream", headers=alpha.org.headers["viewer"]
    ) as r:
        received = frames(r)

    assert [f["event"] for f in received] == ["log", "end"]


# --- stream tokens are single use and streams per user / organization are capped ----------------


def test_a_stream_token_opens_exactly_one_stream(
    client: TestClient, session: Session, alpha: Fixture, ticks: list[Callable[[], None]]
) -> None:
    execution = new_execution(session, alpha)
    url = f"{alpha.base()}/{execution}/stream"
    token = stream_token(client, alpha, execution)

    first = client.get(url, params={"stream_token": token})
    replay = client.get(url, params={"stream_token": token})
    fresh = client.get(url, params={"stream_token": stream_token(client, alpha, execution)})

    assert first.status_code == 200
    assert replay.status_code == 401
    assert fresh.status_code == 200


def _get_elsewhere(client: TestClient, url: str, **kwargs: Any) -> int:  # noqa: ANN401
    """A second client request made while the first stream is open (from a tick, which runs in a
    worker thread so that the event loop stays free to serve it)."""
    return client.get(url, **kwargs).status_code


def _limited(client: TestClient, settings: Settings, **limits: int) -> None:
    app = cast(FastAPI, client.app)
    app.dependency_overrides[get_settings] = lambda: settings.model_copy(update=limits)


def test_concurrent_streams_per_user_are_capped_and_a_closed_stream_frees_its_slot(
    client: TestClient,
    session: Session,
    alpha: Fixture,
    api_settings: Settings,
    ticks: list[Callable[[], None]],
) -> None:
    _limited(client, api_settings, stream_max_per_user=1)
    execution = new_execution(session, alpha, status="RUNNING", started=None, seconds=None)
    url = f"{alpha.base()}/{execution}/stream"
    headers = alpha.org.headers["viewer"]
    seen: list[int] = []

    def second_while_first_is_open() -> None:
        set_status(session, execution, "COMPLETED")
        seen.append(_get_elsewhere(client, url, headers=headers))

    ticks.append(second_while_first_is_open)
    first = client.get(url, headers=headers)
    after = client.get(url, headers=headers)

    assert first.status_code == 200
    assert seen == [429]
    assert after.status_code == 200


def test_concurrent_streams_per_organization_are_capped_across_users(
    client: TestClient,
    session: Session,
    alpha: Fixture,
    api_settings: Settings,
    ticks: list[Callable[[], None]],
) -> None:
    _limited(client, api_settings, stream_max_per_org=1)
    execution = new_execution(session, alpha, status="RUNNING", started=None, seconds=None)
    url = f"{alpha.base()}/{execution}/stream"
    seen: list[int] = []

    def other_user_while_first_is_open() -> None:
        set_status(session, execution, "COMPLETED")
        seen.append(_get_elsewhere(client, url, headers=alpha.org.headers["owner"]))

    ticks.append(other_user_while_first_is_open)
    first = client.get(url, headers=alpha.org.headers["viewer"])

    assert first.status_code == 200
    assert seen == [429]


def test_a_stream_refused_by_the_cap_does_not_burn_its_token(
    client: TestClient,
    session: Session,
    alpha: Fixture,
    api_settings: Settings,
    ticks: list[Callable[[], None]],
) -> None:
    _limited(client, api_settings, stream_max_per_user=1)
    execution = new_execution(session, alpha, status="RUNNING", started=None, seconds=None)
    url = f"{alpha.base()}/{execution}/stream"
    token = stream_token(client, alpha, execution)
    seen: list[int] = []

    def retry_with_token_while_first_is_open() -> None:
        set_status(session, execution, "COMPLETED")
        seen.append(_get_elsewhere(client, url, params={"stream_token": token}))

    ticks.append(retry_with_token_while_first_is_open)
    client.get(url, headers=alpha.org.headers["viewer"])
    retried = client.get(url, params={"stream_token": token})

    assert seen == [429]
    assert retried.status_code == 200
