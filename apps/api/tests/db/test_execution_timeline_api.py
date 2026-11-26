"""ADR-032 API additions: summary vs detail Step forms, payload sizes and the lazy full fetch,
Step additions (model, Tool calls, skip reason, iteration fields), the playground marker and the
serialised event writes' reader side (``last_event_seq``)."""

import json
import uuid
from typing import Any

import pytest
from db_support import Builder
from fastapi.testclient import TestClient
from integration_helpers import Org, make_org
from sqlalchemy import text
from sqlalchemy.orm import Session
from test_execution_observability import (
    Fixture,
    get,
    make_fixture,
    new_event,
    new_execution,
)

CAP = 64 * 1024


@pytest.fixture
def alpha(build: Builder, build_org: Org) -> Fixture:
    return make_fixture(build, build_org)


@pytest.fixture
def beta(client: TestClient, build: Builder) -> Fixture:
    return make_fixture(build, make_org(client, build, "b"))


def add_step(
    session: Session,
    fx: Fixture,
    execution_id: uuid.UUID,
    node_id: str,
    *,
    attempt: int = 1,
    status: str = "COMPLETED",
    input: dict[str, Any] | None = None,  # noqa: A002
    output: dict[str, Any] | None = None,
    details: dict[str, Any] | None = None,
    offset: int = 0,
) -> uuid.UUID:
    step_id = uuid.uuid4()
    session.execute(
        text(
            "insert into execution_steps (id, organization_id, execution_id, node_id, attempt, "
            "status, input, output, details, started_at, created_at) values (:id, :o, :e, :n, :a, "
            ":s, cast(:i as jsonb), cast(:out as jsonb), cast(:d as jsonb), "
            "timestamptz '2030-01-01 12:00:00+00' + make_interval(secs => :off), "
            "timestamptz '2030-01-01 12:00:00+00' + make_interval(secs => :off))"
        ),
        {
            "id": step_id,
            "o": fx.org.id,
            "e": execution_id,
            "n": node_id,
            "a": attempt,
            "s": status,
            "i": None if input is None else json.dumps(input),
            "out": None if output is None else json.dumps(output),
            "d": None if details is None else json.dumps(details),
            "off": offset,
        },
    )
    return step_id


def test_execution_detail_is_a_summary_with_payload_sizes_and_step_additions(
    client: TestClient, session: Session, alpha: Fixture
) -> None:
    execution = new_execution(session, alpha, status="RUNNING", seconds=None)
    new_event(session, alpha, execution, "hello")
    parent = add_step(
        session,
        alpha,
        execution,
        "loop",
        input={"a": "é"},
        output={"b": 1},
        details={
            "model": "gpt-test",
            "iteration_index": 2,
            "iteration_total": 20,
            "tool_calls": [{"name": "search", "would_have_called": True}],
        },
    )
    add_step(
        session,
        alpha,
        execution,
        "other",
        status="SKIPPED",
        details={"skip_reason": "branch not taken", "parent_step_id": str(parent)},
        offset=1,
    )

    body = get(client, alpha, f"/{execution}").json()

    first, second = body["steps"]
    assert "input" not in first and "output" not in first
    assert first["input_bytes"] == len(json.dumps({"a": "é"}, ensure_ascii=False).encode())
    assert first["output_bytes"] == len(b'{"b": 1}')
    assert first["model"] == "gpt-test"
    assert (first["iteration_index"], first["iteration_total"]) == (2, 20)
    assert first["tool_call_count"] == 1
    assert first["would_have_called"] is True
    assert second["would_have_called"] is False
    assert second["skip_reason"] == "branch not taken"
    assert second["parent_step_id"] == str(parent)
    assert second["input_bytes"] is None
    assert body["last_event_seq"] > 0
    assert body["steps_total"] == 2


def test_control_flow_details_are_exposed_on_the_step_summary(
    client: TestClient, session: Session, alpha: Fixture
) -> None:
    """ADR-024: a Branch's chosen path, a Join's policy and path outcomes, a For-Each's counts."""
    execution = new_execution(session, alpha)
    add_step(session, alpha, execution, "br", details={"branch": "big"})
    add_step(
        session,
        alpha,
        execution,
        "j",
        details={
            "join": {
                "policy": "any",
                "inputs": [{"node_id": "a", "status": "completed"}, {"node_id": "b"}, "junk"],
            }
        },
        offset=1,
    )
    add_step(
        session, alpha, execution, "loop", details={"for_each": {"count": 4, "failed": 1}}, offset=2
    )

    branch, join, loop = get(client, alpha, f"/{execution}").json()["steps"]

    assert branch["branch"] == "big"
    assert join["join"] == {"policy": "any", "inputs": [{"node_id": "a", "status": "completed"}]}
    assert loop["for_each"] == {"count": 4, "failed": 1}
    assert branch["join"] is None and branch["for_each"] is None


def test_step_detail_returns_redacted_payloads_and_tool_calls(
    client: TestClient, session: Session, alpha: Fixture
) -> None:
    execution = new_execution(session, alpha)
    step = add_step(
        session,
        alpha,
        execution,
        "agent",
        input={"api_key": "sk-live-abcdefghijklmnop", "q": "x"},
        details={
            "model": "m",
            "tool_calls": [
                {
                    "name": "web.search",
                    "arguments": {"q": "cats"},
                    "result": None,
                    "would_have_called": True,
                    "duration_ms": 0,
                }
            ],
        },
    )

    body = get(client, alpha, f"/{execution}/steps/{step}").json()

    assert "sk-live" not in json.dumps(body)
    assert body["input"]["q"] == "x"
    assert body["output"] is None
    call = body["tool_calls"][0]
    assert call["name"] == "web.search" and call["would_have_called"] is True
    assert call["arguments"] == {"q": "cats"} and call["result"] is None


def test_step_detail_exposes_the_evaluator_attempts_redacted_and_in_order(
    client: TestClient, session: Session, alpha: Fixture
) -> None:
    """ADR-027: one Step, every Agent attempt and Evaluator call, for the ADR-032 inspector."""
    execution = new_execution(session, alpha)
    attempts = [
        {"attempt": 1, "phase": "generation", "output": {"api_key": "sk-live-abcdefghijklmnop"}},
        {"attempt": 1, "phase": "evaluation", "verdict": "fail", "reasons": ["rude"]},
    ]
    step = add_step(
        session,
        alpha,
        execution,
        "agent",
        details={
            "evaluation": {"outcome": "exhausted_failed", "verified": False, "attempts": attempts}
        },
    )
    plain = add_step(session, alpha, execution, "plain", offset=1)

    body = get(client, alpha, f"/{execution}/steps/{step}").json()

    assert "sk-live" not in json.dumps(body)
    evaluation = body["evaluation"]
    assert evaluation["outcome"] == "exhausted_failed" and evaluation["verified"] is False
    assert [(a["attempt"], a["phase"]) for a in evaluation["attempts"]] == [
        (1, "generation"),
        (1, "evaluation"),
    ]
    assert get(client, alpha, f"/{execution}/steps/{plain}").json()["evaluation"] is None


def test_a_payload_over_64_kib_is_previewed_and_fetched_in_full_on_demand(
    client: TestClient, session: Session, alpha: Fixture
) -> None:
    execution = new_execution(session, alpha)
    big = {"text": "é" * 50_000}  # 100 KB of UTF-8
    step = add_step(session, alpha, execution, "big", output=big)

    detail = get(client, alpha, f"/{execution}/steps/{step}").json()

    total = len(json.dumps(big, ensure_ascii=False).encode())
    assert total > CAP
    assert detail["output"] is None
    assert detail["output_bytes"] == total
    assert 0 < len(detail["output_preview"].encode()) <= CAP
    full = get(client, alpha, f"/{execution}/steps/{step}/payload", part="output").json()
    assert full["data"] == big and full["bytes"] == total
    assert get(client, alpha, f"/{execution}/steps/{step}/payload", part="nope").status_code == 422


def test_steps_pages_apply_the_same_cap(
    client: TestClient, session: Session, alpha: Fixture
) -> None:
    execution = new_execution(session, alpha)
    add_step(session, alpha, execution, "big", output={"t": "x" * 100_000})

    item = get(client, alpha, f"/{execution}/steps").json()["items"][0]

    assert item["output"] is None and item["output_bytes"] > CAP


def test_another_organizations_step_and_a_missing_one_are_both_404(
    client: TestClient, session: Session, alpha: Fixture, beta: Fixture
) -> None:
    execution = new_execution(session, alpha)
    step = add_step(session, alpha, execution, "n", output={"a": 1})

    other = client.get(
        f"{beta.base()}/{execution}/steps/{step}", headers=beta.org.headers["viewer"]
    )
    missing = get(client, alpha, f"/{execution}/steps/{uuid.uuid4()}")

    assert other.status_code == 404 and missing.status_code == 404
    assert other.json() == missing.json()  # no hint of existence


def test_the_playground_marker_is_read_from_the_execution_record(
    client: TestClient, session: Session, alpha: Fixture
) -> None:
    normal = new_execution(session, alpha)
    # a Playground run has an Agent and no Workflow (ADR-020's shape check)
    agent = session.execute(
        text(
            "insert into agent_definitions (organization_id, name, config) values (:o, :n, "
            "cast('{}' as jsonb)) returning id"
        ),
        {"o": alpha.org.id, "n": f"agent-{uuid.uuid4()}"},
    ).scalar_one()
    marked = new_execution(session, alpha, created_offset=1)
    session.execute(
        text(
            "update workflow_executions set trigger_type = 'playground', workflow_id = null, "
            "workflow_version_id = null, agent_id = :a where id = :i"
        ),
        {"i": marked, "a": agent},
    )

    assert get(client, alpha, f"/{normal}").json()["playground"] is False
    assert get(client, alpha, f"/{marked}").json()["playground"] is True
    items = {i["id"]: i for i in get(client, alpha, "").json()["items"]}
    assert items[str(marked)]["playground"] is True and items[str(normal)]["playground"] is False
