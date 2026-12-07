"""Execution history search/filters and the usage insights aggregate.

Rows are written with plain SQL, the way a worker would write them (see the ADR-016 tests).
"""

import datetime as dt
import json
import uuid
from dataclasses import dataclass
from typing import Any

import pytest
from db_support import Builder, FakeClock
from fastapi.testclient import TestClient
from integration_helpers import Org, make_org
from sqlalchemy import text
from sqlalchemy.orm import Session

NOW = dt.datetime(2030, 1, 1, 12, 0, tzinfo=dt.UTC)  # FakeClock's "now"


@dataclass
class Wf:
    id: uuid.UUID
    version: uuid.UUID


def workflow(build: Builder, org: uuid.UUID, name: str) -> Wf:
    wid = build.workflow(org, build.project(org, f"p-{name}"), name)
    return Wf(wid, build.version(org, wid))


def run(
    session: Session,
    org: uuid.UUID,
    wf: Wf,
    *,
    at: dt.datetime = NOW,
    status: str = "COMPLETED",
    trigger: str = "manual",
    error: dict[str, Any] | None = None,
    output: dict[str, Any] | None = None,
) -> uuid.UUID:
    execution_id = uuid.uuid4()
    finished = status in {"COMPLETED", "FAILED", "CANCELLED"}
    session.execute(
        text(
            "insert into workflow_executions (id, organization_id, workflow_id, "
            "workflow_version_id, trigger_type, temporal_workflow_id, status, error, output, "
            "started_at, finished_at, created_at) values (:id, :o, :w, :v, :tr, :t, :s, "
            "cast(:err as jsonb), cast(:out as jsonb), :c, :fin, :c)"
        ),
        {
            "id": execution_id,
            "o": org,
            "w": wf.id,
            "v": wf.version,
            "tr": trigger,
            "t": f"execution-{execution_id}",
            "s": status,
            "err": json.dumps(error) if error else None,
            "out": json.dumps(output) if output else None,
            "c": at,
            "fin": at + dt.timedelta(seconds=3) if finished else None,
        },
    )
    return execution_id


def step(
    session: Session,
    org: uuid.UUID,
    execution_id: uuid.UUID,
    node_id: str,
    *,
    seconds: float = 1.0,
    details: dict[str, Any] | None = None,
    output: dict[str, Any] | None = None,
    at: dt.datetime = NOW,
    attempt: int = 1,
    status: str = "COMPLETED",
) -> None:
    session.execute(
        text(
            "insert into execution_steps (organization_id, execution_id, node_id, attempt, "
            "status, details, output, started_at, finished_at, created_at) values "
            "(:o, :e, :n, :a, :s, cast(:d as jsonb), cast(:out as jsonb), :st, :fin, :st)"
        ),
        {
            "o": org,
            "e": execution_id,
            "n": node_id,
            "a": attempt,
            "s": status,
            "d": json.dumps(details) if details else None,
            "out": json.dumps(output) if output else None,
            "st": at,
            "fin": at + dt.timedelta(seconds=seconds),
        },
    )


def usage(prompt: int, completion: int, cost: str | None, **extra: Any) -> dict[str, Any]:  # noqa: ANN401
    return {
        "llm_calls": 1,
        "prompt_tokens": prompt,
        "completion_tokens": completion,
        "estimated_cost_usd": cost,
        **extra,
    }


def history(client: TestClient, org: Org, role: str = "viewer", **params: Any) -> Any:  # noqa: ANN401
    response = client.get(
        f"/organizations/{org.id}/executions", headers=org.headers[role], params=params
    )
    assert response.status_code == 200, response.text
    return response.json()


def ids(page: dict[str, Any]) -> list[str]:
    return [item["id"] for item in page["items"]]


# --- search and filters ----------------------------------------------------------------------


def test_history_is_filtered_by_trigger_type(
    client: TestClient, session: Session, build: Builder, build_org: Org
) -> None:
    wf = workflow(build, build_org.id, "Daily digest")
    manual = run(session, build_org.id, wf)
    scheduled = run(session, build_org.id, wf, trigger="schedule", at=NOW - dt.timedelta(hours=1))

    assert ids(history(client, build_org, trigger_type="schedule")) == [str(scheduled)]
    assert ids(history(client, build_org, trigger_type="manual")) == [str(manual)]


def test_an_unknown_trigger_type_is_a_client_error(client: TestClient, build_org: Org) -> None:
    response = client.get(
        f"/organizations/{build_org.id}/executions",
        headers=build_org.headers["viewer"],
        params={"trigger_type": "nonsense"},
    )
    assert response.status_code == 422


def test_history_is_filtered_by_a_created_at_range_from_inclusive_to_exclusive(
    client: TestClient, session: Session, build: Builder, build_org: Org
) -> None:
    wf = workflow(build, build_org.id, "Range")
    day = dt.timedelta(days=1)
    old = run(session, build_org.id, wf, at=NOW - 3 * day)
    edge = run(session, build_org.id, wf, at=NOW - 2 * day)
    mid = run(session, build_org.id, wf, at=NOW - day)
    new = run(session, build_org.id, wf, at=NOW)

    page = history(
        client,
        build_org,
        created_from=(NOW - 2 * day).isoformat(),
        created_to=NOW.isoformat(),
    )

    assert ids(page) == [str(mid), str(edge)]
    assert str(old) not in ids(page) and str(new) not in ids(page)


def test_a_range_that_ends_before_it_starts_is_a_client_error(
    client: TestClient, build_org: Org
) -> None:
    response = client.get(
        f"/organizations/{build_org.id}/executions",
        headers=build_org.headers["viewer"],
        params={"created_from": NOW.isoformat(), "created_to": (NOW - dt.timedelta(1)).isoformat()},
    )
    assert response.status_code == 422


def test_search_matches_the_workflow_name_and_the_failure_reason_case_insensitively(
    client: TestClient, session: Session, build: Builder, build_org: Org
) -> None:
    invoices = workflow(build, build_org.id, "Invoice Chaser")
    other = workflow(build, build_org.id, "Newsletter")
    by_name = run(session, build_org.id, invoices)
    by_reason = run(
        session,
        build_org.id,
        other,
        status="FAILED",
        error={"type": "tool_failed", "message": "Gmail quota exceeded"},
        at=NOW - dt.timedelta(minutes=1),
    )
    run(session, build_org.id, other, at=NOW - dt.timedelta(minutes=2))

    assert ids(history(client, build_org, q="invoice")) == [str(by_name)]
    assert ids(history(client, build_org, q="QUOTA")) == [str(by_reason)]
    assert ids(history(client, build_org, q="tool_failed")) == [str(by_reason)]


def test_search_never_looks_inside_outputs_or_step_payloads(
    client: TestClient, session: Session, build: Builder, build_org: Org
) -> None:
    wf = workflow(build, build_org.id, "Mail sorter")
    execution = run(session, build_org.id, wf, output={"summary": "secret-project-zebra"})
    step(session, build_org.id, execution, "a1", output={"body": "secret-project-zebra"})

    assert history(client, build_org, q="zebra")["items"] == []


def test_search_wildcards_are_matched_literally(
    client: TestClient, session: Session, build: Builder, build_org: Org
) -> None:
    run(session, build_org.id, workflow(build, build_org.id, "Plain"))
    literal = run(
        session,
        build_org.id,
        workflow(build, build_org.id, "100% done_now"),
        at=NOW - dt.timedelta(minutes=1),
    )

    assert ids(history(client, build_org, q="%")) == [str(literal)]
    assert ids(history(client, build_org, q="_")) == [str(literal)]


def test_cursor_pagination_keeps_every_filter(
    client: TestClient, session: Session, build: Builder, build_org: Org
) -> None:
    wf = workflow(build, build_org.id, "Paged report")
    noise = workflow(build, build_org.id, "Noise")
    wanted = []
    for i in range(5):
        at = NOW - dt.timedelta(minutes=i)
        wanted.append(run(session, build_org.id, wf, at=at, trigger="schedule"))
        run(session, build_org.id, wf, at=at, trigger="manual")
        run(session, build_org.id, noise, at=at, trigger="schedule")

    filters: dict[str, Any] = {"q": "paged", "trigger_type": "schedule", "limit": 2}
    seen: list[str] = []
    cursor: str | None = None
    for _ in range(4):
        params = {**filters, **({"cursor": cursor} if cursor else {})}
        page = history(client, build_org, **params)
        seen += ids(page)
        cursor = page["next_cursor"]
        if cursor is None:
            break

    assert seen == [str(i) for i in wanted]


def test_search_does_not_see_other_organizations(
    client: TestClient, session: Session, build: Builder, build_org: Org
) -> None:
    other = make_org(client, build, "b")
    run(session, other.id, workflow(build, other.id, "Shared name"))

    assert history(client, build_org, q="shared")["items"] == []


# --- insights ----------------------------------------------------------------------------------

FROM = "2029-12-26T00:00:00Z"  # a 7-day window ending at the end of NOW's day
TO = "2030-01-02T00:00:00Z"
DAY = dt.timedelta(days=1)


def typed_workflow(
    session: Session, build: Builder, org: uuid.UUID, name: str, nodes: dict[str, str]
) -> Wf:
    wid = build.workflow(org, build.project(org, f"p-{name}"), name)
    definition = {"nodes": [{"id": k, "type": v} for k, v in nodes.items()], "edges": []}
    version = session.execute(
        text(
            "insert into workflow_versions (organization_id, workflow_id, version_number, "
            "definition) values (:o, :w, 1, cast(:d as jsonb)) returning id"
        ),
        {"o": org, "w": wid, "d": json.dumps(definition)},
    ).scalar_one()
    return Wf(wid, version)


def approval(
    session: Session,
    org: Org,
    execution_id: uuid.UUID,
    status: str,
    *,
    at: dt.datetime,
    after: dt.timedelta | None = None,
    tool: str | None = None,
) -> None:
    decided = at + after if after is not None else None
    session.execute(
        text(
            "insert into approval_requests (organization_id, execution_id, node_id, status, "
            "requested_action, expires_at, decided_by_id, decided_at, tool_name, "
            "arguments_digest, created_at) values (:o, :e, 'approve', :s, "
            'cast(\'{"to": "x@example.com"}\' as jsonb), :exp, :by, :dec, :tool, :dig, :c)'
        ),
        {
            "o": org.id,
            "e": execution_id,
            "s": status,
            "exp": at + DAY,
            "by": org.user_ids["admin"] if status in {"approved", "rejected"} else None,
            "dec": decided,
            "tool": tool,
            "dig": "d" * 64 if tool else None,
            "c": at,
        },
    )


def insight(client: TestClient, org: Org, view: str, role: str = "viewer", **params: Any) -> Any:  # noqa: ANN401
    params = {"from": FROM, "to": TO, **params}
    return client.get(
        f"/organizations/{org.id}/insights/{view}", headers=org.headers[role], params=params
    )


def body(client: TestClient, org: Org, view: str, **params: Any) -> Any:  # noqa: ANN401
    response = insight(client, org, view, **params)
    assert response.status_code == 200, response.text
    return response.json()


@pytest.fixture
def seeded(session: Session, build: Builder, build_org: Org) -> dict[str, Any]:
    """Two workflows over the last few days, with agent steps that carry usage and approvals."""
    org = build_org.id
    digest = typed_workflow(session, build, org, "Digest", {"a1": "agent", "start": "trigger"})
    triage = workflow(build, org, "Triage")
    agent = build.agent(org, "Sorter")
    version = str(build.agent_version(org, agent))
    hour = dt.timedelta(hours=1)
    timeout = "Timeout after {}s calling {}"

    a = run(session, org, digest, at=NOW - hour)
    step(session, org, a, "a1", seconds=2, at=NOW - hour,
         details=usage(100, 20, "0.01", model="gpt-x", agent_version_id=version))  # fmt: skip
    step(session, org, a, "start", seconds=0.5, at=NOW - hour)
    b = run(session, org, digest, status="FAILED", at=NOW - DAY,
            error={"message": timeout.format(30, uuid.uuid4())})  # fmt: skip
    step(session, org, b, "a1", seconds=1, at=NOW - DAY, status="FAILED")
    step(session, org, b, "a1", seconds=4, at=NOW - DAY, attempt=2,
         details=usage(50, 10, None, model="gpt-x", agent_version_id=version))  # fmt: skip
    c = run(session, org, triage, status="RUNNING", trigger="schedule", at=NOW - 2 * DAY)
    step(session, org, c, "classify", seconds=10, at=NOW - 2 * DAY,
         details=usage(5, 5, "0.002", model="mini"))  # fmt: skip
    d = run(session, org, triage, status="FAILED", at=NOW - 3 * DAY,
            error={"message": timeout.format(45, uuid.uuid4())})  # fmt: skip
    run(session, org, triage, at=NOW - 10 * DAY)  # the previous period
    run(session, org, triage, at=NOW - 40 * DAY)  # outside both

    approval(session, build_org, a, "approved", at=NOW - hour, after=dt.timedelta(seconds=60),
             tool="gmail.send")  # fmt: skip
    approval(session, build_org, b, "pending", at=NOW - DAY)
    approval(session, build_org, c, "rejected", at=NOW - 2 * DAY,
             after=dt.timedelta(seconds=120), tool="gmail.send")  # fmt: skip
    approval(session, build_org, d, "expired", at=NOW - 3 * DAY, after=DAY)
    return {"digest": digest, "triage": triage, "agent": agent, "runs": (a, b, c, d)}


def test_overview_kpis_compare_with_the_previous_equal_period(
    client: TestClient, seeded: dict[str, Any], build_org: Org
) -> None:
    kpis = body(client, build_org, "overview")["kpis"]

    assert kpis["runs"] == {"value": 4, "previous": 1}
    assert kpis["failed"] == {"value": 2, "previous": 0}
    assert kpis["success_rate"]["value"] == pytest.approx(1 / 3)
    assert kpis["success_rate"]["previous"] == 1.0
    assert kpis["p50_duration_ms"] == {"value": 3000, "previous": 3000}
    assert kpis["p95_duration_ms"]["value"] == 3000
    assert kpis["total_tokens"] == {"value": 190, "previous": 0}
    assert kpis["estimated_cost_usd"] == {"value": "0.012", "previous": "0", "complete": False}
    assert kpis["approvals_waiting"] == 1


def test_overview_series_has_one_bucket_per_day_stacked_by_status(
    client: TestClient, seeded: dict[str, Any], build_org: Org
) -> None:
    overview = body(client, build_org, "overview")

    assert overview["range"]["bucket"] == "day"
    series = overview["series"]
    assert [p["start"][:10] for p in series] == [
        "2029-12-26", "2029-12-27", "2029-12-28", "2029-12-29",
        "2029-12-30", "2029-12-31", "2030-01-01",
    ]  # fmt: skip
    last = series[-1]
    assert (last["completed"], last["failed"], last["other"]) == (1, 0, 0)
    assert last["total_tokens"] == 120 and last["estimated_cost_usd"] == "0.01"
    assert (series[-2]["failed"], series[-3]["other"], series[-4]["failed"]) == (1, 1, 1)
    assert sorted((t["trigger_type"], t["runs"]) for t in overview["triggers"]) == [
        ("manual", 3),
        ("schedule", 1),
    ]


def test_a_range_of_one_day_or_less_is_bucketed_by_hour(
    client: TestClient, seeded: dict[str, Any], build_org: Org
) -> None:
    overview = body(client, build_org, "overview", **{"from": "2030-01-01T00:00:00Z", "to": TO})

    assert overview["range"]["bucket"] == "hour"
    assert len(overview["series"]) == 24
    assert overview["series"][11]["completed"] == 1  # 11:00 UTC


def test_every_view_can_be_narrowed_to_one_workflow(
    client: TestClient, seeded: dict[str, Any], build_org: Org
) -> None:
    triage = str(seeded["triage"].id)

    overview = body(client, build_org, "overview", workflow_id=triage)
    assert overview["kpis"]["runs"]["value"] == 2
    assert overview["kpis"]["total_tokens"]["value"] == 10
    assert overview["range"]["workflow_id"] == triage
    assert [
        w["name"] for w in body(client, build_org, "workflows", workflow_id=triage)["items"]
    ] == ["Triage"]
    assert body(client, build_org, "approvals", workflow_id=triage)["totals"]["total"] == 2
    assert len(body(client, build_org, "failures", workflow_id=triage)["groups"]) == 1


def test_workflows_table_has_measures_last_run_and_a_sparkline(
    client: TestClient, seeded: dict[str, Any], build_org: Org
) -> None:
    items = body(client, build_org, "workflows")["items"]

    assert [w["name"] for w in items] == ["Digest", "Triage"]
    digest = items[0]
    assert digest["workflow_id"] == str(seeded["digest"].id)
    assert (digest["runs"], digest["failures"]) == (2, 1)
    assert digest["success_rate"] == pytest.approx(0.5)
    assert (digest["p50_duration_ms"], digest["p95_duration_ms"]) == (3000, 3000)
    assert (digest["prompt_tokens"], digest["completion_tokens"]) == (150, 30)
    assert digest["total_tokens"] == 180
    assert (digest["estimated_cost_usd"], digest["cost_complete"]) == ("0.01", False)
    assert digest["last_run_status"] == "COMPLETED"
    assert digest["last_run_at"].startswith("2030-01-01T11:00")
    assert digest["sparkline"] == [0, 0, 0, 0, 0, 1, 1]


def test_models_and_agents_report_tokens_cost_share_and_latency(
    client: TestClient, seeded: dict[str, Any], build_org: Org
) -> None:
    result = body(client, build_org, "models")

    models = {m["model"]: m for m in result["models"]}
    gpt = models["gpt-x"]
    assert (gpt["steps"], gpt["llm_calls"]) == (2, 2)
    assert (gpt["prompt_tokens"], gpt["completion_tokens"], gpt["total_tokens"]) == (150, 30, 180)
    assert (gpt["estimated_cost_usd"], gpt["cost_complete"]) == ("0.01", False)
    assert gpt["cost_share"] == pytest.approx(0.01 / 0.012)
    assert gpt["avg_latency_ms"] == 3000
    assert models["mini"]["cost_share"] == pytest.approx(0.002 / 0.012)
    [sorter] = result["agents"]
    assert (sorter["agent_id"], sorter["agent_name"]) == (str(seeded["agent"]), "Sorter")
    assert sorter["total_tokens"] == 180


def test_steps_per_node_and_type_with_failures_retries_and_percentiles(
    client: TestClient, seeded: dict[str, Any], build_org: Org
) -> None:
    result = body(client, build_org, "steps")

    nodes = {n["node_id"]: n for n in result["nodes"]}
    a1 = nodes["a1"]
    assert (a1["node_type"], a1["workflow_name"]) == ("agent", "Digest")
    assert (a1["runs"], a1["failures"], a1["retries"]) == (3, 1, 1)
    assert a1["failure_rate"] == pytest.approx(1 / 3)
    assert a1["p50_duration_ms"] == 2000
    assert a1["p95_duration_ms"] == 3800
    assert nodes["classify"]["node_type"] == "unknown"  # not in its version's definition
    types = {t["node_type"]: t for t in result["node_types"]}
    assert types["agent"]["runs"] == 3 and types["trigger"]["runs"] == 1
    assert result["slowest"][0]["node_id"] == "classify"
    assert [n["node_id"] for n in result["failing"]] == ["a1"]


def test_failures_are_grouped_by_reason_without_ids_and_numbers(
    client: TestClient, seeded: dict[str, Any], build_org: Org
) -> None:
    result = body(client, build_org, "failures")
    _, b, _, d = seeded["runs"]

    [group] = result["groups"]
    assert group["reason"] == "Timeout after #s calling <id>"
    assert group["count"] == 2
    assert group["first_seen"].startswith("2029-12-29T12:00")
    assert group["last_seen"].startswith("2029-12-31T12:00")
    assert [w["name"] for w in group["workflows"]] == ["Digest", "Triage"]
    assert group["example_execution_ids"] == [str(b), str(d)]
    trend = {p["start"][:10]: p for p in result["trend"]}
    assert trend["2029-12-29"]["failure_rate"] == 1.0
    assert trend["2030-01-01"]["failure_rate"] == 0.0
    assert trend["2029-12-30"]["failure_rate"] is None  # nothing finished that day


def test_approvals_counts_decision_time_and_breakdowns(
    client: TestClient, seeded: dict[str, Any], build_org: Org
) -> None:
    result = body(client, build_org, "approvals")

    assert result["totals"] == {
        "total": 4,
        "pending": 1,
        "approved": 1,
        "rejected": 1,
        "expired": 1,
        "median_decision_ms": 90000,
    }
    tools = {t["tool_name"]: t for t in result["by_tool"]}
    assert tools["gmail.send"]["total"] == 2 and tools[None]["total"] == 2
    assert {w["name"]: w["total"] for w in result["by_workflow"]} == {"Digest": 2, "Triage": 2}


def test_no_view_returns_inputs_outputs_or_payloads(
    client: TestClient, session: Session, build: Builder, build_org: Org
) -> None:
    wf = workflow(build, build_org.id, "Private")
    execution = run(session, build_org.id, wf, output={"body": "private-mail-zebra"},
                    status="FAILED", error={"message": "failed"}, at=NOW - DAY)  # fmt: skip
    step(session, build_org.id, execution, "a1", output={"body": "private-mail-zebra"},
         at=NOW - DAY, details=usage(1, 1, "0.1", model="m"))  # fmt: skip

    for view in ("overview", "workflows", "models", "steps", "failures", "approvals"):
        assert "zebra" not in insight(client, build_org, view).text


def test_an_empty_period_has_zeros_and_empty_lists(
    client: TestClient, seeded: dict[str, Any], build_org: Org
) -> None:
    params = {"from": "2031-01-01T00:00:00Z", "to": "2031-01-08T00:00:00Z"}

    overview = body(client, build_org, "overview", **params)
    assert overview["kpis"]["runs"]["value"] == 0
    assert overview["kpis"]["success_rate"]["value"] is None
    assert overview["kpis"]["p50_duration_ms"]["value"] is None
    assert overview["kpis"]["estimated_cost_usd"] == {
        "value": "0",
        "previous": "0",
        "complete": True,
    }
    assert len(overview["series"]) == 7
    assert all(p["completed"] + p["failed"] + p["other"] == 0 for p in overview["series"])
    assert overview["triggers"] == []
    assert body(client, build_org, "workflows", **params)["items"] == []
    assert body(client, build_org, "models", **params) | {"range": None} == {
        "range": None,
        "models": [],
        "agents": [],
    }
    steps = body(client, build_org, "steps", **params)
    assert steps["nodes"] == steps["slowest"] == steps["failing"] == []
    assert body(client, build_org, "failures", **params)["groups"] == []
    assert body(client, build_org, "approvals", **params)["totals"]["total"] == 0


def test_a_bad_range_is_a_client_error(client: TestClient, build_org: Org) -> None:
    assert insight(client, build_org, "overview", **{"from": TO, "to": FROM}).status_code == 422
    too_long = {"from": "2028-01-01T00:00:00Z", "to": TO}
    assert insight(client, build_org, "overview", **too_long).status_code == 422


def test_the_default_range_is_the_last_7_days(client: TestClient, build_org: Org) -> None:
    response = client.get(
        f"/organizations/{build_org.id}/insights/overview", headers=build_org.headers["viewer"]
    )
    assert response.status_code == 200
    assert response.json()["range"]["until"].startswith("2030-01-01T12:00")
    assert response.json()["range"]["since"].startswith("2029-12-25T12:00")


def test_insights_are_scoped_to_the_organization_and_need_membership(
    client: TestClient, session: Session, build: Builder, build_org: Org, clock: FakeClock
) -> None:
    other = make_org(client, build, "b")
    theirs = run(session, other.id, workflow(build, other.id, "Theirs"), status="FAILED",
                 error={"message": "their failure"}, at=NOW - DAY)  # fmt: skip
    step(session, other.id, theirs, "x", details=usage(9, 9, "1", model="their-model"))
    approval(session, other, theirs, "pending", at=NOW - DAY)

    for view in ("overview", "workflows", "models", "steps", "failures", "approvals"):
        text_ = insight(client, build_org, view).text
        assert "Theirs" not in text_ and "their" not in text_
    assert body(client, build_org, "overview")["kpis"]["approvals_waiting"] == 0
    assert body(client, build_org, "overview")["kpis"]["runs"]["value"] == 0

    foreign = client.get(
        f"/organizations/{other.id}/insights/overview", headers=build_org.headers["owner"]
    )
    assert foreign.status_code in {403, 404}
    assert client.get(f"/organizations/{build_org.id}/insights/overview").status_code == 401
