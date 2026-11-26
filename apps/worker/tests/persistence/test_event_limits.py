"""ADR-016: execution_events cannot grow without bound (event cap, size cap, retention purge)."""

import datetime as dt
import json
import threading
import uuid
from typing import Any

import pytest
from db_support import Builder
from execution_support import graph, trigger
from pg_fixtures import engine, store, throwaway_database  # noqa: F401
from sqlalchemy import Engine, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from agentflow_execution import ExecutionStatus
from worker.postgres_store import (
    DEFAULT_EVENT_RETENTION_DAYS,
    MAX_EVENT_DATA_BYTES,
    MAX_EVENTS_PER_EXECUTION,
    PostgresExecutionStore,
)


def seed_execution(engine: Engine, *, status: str = "RUNNING") -> tuple[uuid.UUID, uuid.UUID]:
    with Session(engine) as session:
        build = Builder(session)
        org = session.execute(
            text("insert into organizations (name, slug) values (:s, :s) returning id"),
            {"s": f"org-{uuid.uuid4().hex[:12]}"},
        ).scalar_one()
        workflow = build.workflow(org, build.project(org, uuid.uuid4().hex), uuid.uuid4().hex)
        version = session.execute(
            text(
                "insert into workflow_versions "
                "(organization_id, workflow_id, version_number, definition) "
                "values (:o, :w, 1, cast(:d as jsonb)) returning id"
            ),
            {"o": org, "w": workflow, "d": json.dumps(graph([trigger()], []))},
        ).scalar_one()
        execution = build.execution(org, workflow, version, status=status)
        session.commit()
    return org, execution


def events(engine: Engine, execution: uuid.UUID) -> list[Any]:
    with engine.connect() as conn:
        return list(
            conn.execute(
                text(
                    "select seq, kind, level, message, data from execution_events "
                    "where execution_id = :e order by seq"
                ),
                {"e": execution},
            )
            .mappings()
            .all()
        )


def test_a_runaway_execution_stops_at_the_event_cap_with_a_final_truncated_marker(
    engine: Engine,
    store: PostgresExecutionStore,  # noqa: F811
) -> None:
    org, execution = seed_execution(engine)

    store.record_skipped(org, execution, [f"n{i}" for i in range(MAX_EVENTS_PER_EXECUTION + 50)])
    store.finish_execution(org, execution, ExecutionStatus.FAILED, None, {"message": "boom"})

    rows = events(engine, execution)
    assert len(rows) == MAX_EVENTS_PER_EXECUTION + 1
    marker = rows[-1]
    assert "truncated" in marker["message"]
    assert marker["level"] == "warning"
    assert marker["data"]["truncated"] is True
    assert sum(1 for r in rows if r["data"].get("truncated")) == 1


def test_an_oversized_event_payload_is_replaced_by_a_marker(
    engine: Engine,
    store: PostgresExecutionStore,  # noqa: F811
) -> None:
    org, execution = seed_execution(engine)
    store.begin_step(org, execution, "a", 1, {})

    store.fail_step(org, execution, "a", 1, {"type": "Boom", "message": "x" * 500_000})

    failed = [r for r in events(engine, execution) if r["data"].get("status") == "FAILED"]
    assert len(failed) == 1
    assert len(json.dumps(failed[0]["data"])) <= MAX_EVENT_DATA_BYTES
    assert failed[0]["data"]["data_truncated"] is True
    assert len(failed[0]["message"]) < 5_000


def test_purge_removes_old_events_of_finished_executions_only(
    engine: Engine,
    store: PostgresExecutionStore,  # noqa: F811
) -> None:
    org, done = seed_execution(engine, status="COMPLETED")
    _, running = seed_execution(engine, status="RUNNING")
    old = dt.datetime.now(dt.UTC) - dt.timedelta(days=DEFAULT_EVENT_RETENTION_DAYS + 5)
    recent = dt.datetime.now(dt.UTC) - dt.timedelta(days=1)
    with engine.begin() as conn:
        for execution, when in ((done, old), (done, recent), (running, old)):
            org_id = conn.execute(
                text("select organization_id from workflow_executions where id = :e"),
                {"e": execution},
            ).scalar_one()
            conn.execute(
                text(
                    "insert into execution_events (organization_id, execution_id, kind, level, "
                    "message, created_at) values (:o, :e, 'log', 'info', 'm', :c)"
                ),
                {"o": org_id, "e": execution, "c": when},
            )

    purged = store.purge_execution_events()

    assert purged >= 1
    assert len(events(engine, done)) == 1  # the recent one
    assert len(events(engine, running)) == 1  # not finished: kept however old
    # a regular delete is still refused: the log stays append-only outside the purge
    with pytest.raises(DBAPIError), engine.begin() as conn:
        conn.execute(text("delete from execution_events where execution_id = :e"), {"e": done})
    assert org  # silence unused


def test_usage_numbers_are_stored_as_whole_non_negative_numbers(
    engine: Engine,
    store: PostgresExecutionStore,  # noqa: F811
) -> None:
    org, execution = seed_execution(engine)
    store.begin_step(org, execution, "a", 1, {})

    store.complete_step(
        org,
        execution,
        "a",
        1,
        {},
        {
            "prompt_tokens": "12.5",
            "completion_tokens": {"nested": 1},
            "llm_calls": -3,
            "estimated_cost_usd": "0.01",
        },
    )

    with engine.connect() as conn:
        details = conn.execute(
            text("select details from execution_steps where execution_id = :e"), {"e": execution}
        ).scalar_one()
    assert details["prompt_tokens"] == 12
    assert details["completion_tokens"] == 0
    assert details["llm_calls"] == 0
    assert details["estimated_cost_usd"] == "0.01"


def test_a_skipped_step_records_why_it_was_skipped_in_the_row_and_the_event(
    engine: Engine,
    store: PostgresExecutionStore,  # noqa: F811
) -> None:
    org, execution = seed_execution(engine)

    store.record_skipped(org, execution, ["unchosen"])

    with engine.connect() as conn:
        details = conn.execute(
            text("select details from execution_steps where execution_id = :e"), {"e": execution}
        ).scalar_one()
    assert details == {"skip_reason": "branch not taken"}
    assert events(engine, execution)[0]["data"] == {
        "status": "SKIPPED",
        "skip_reason": "branch not taken",
    }


def test_event_writes_of_one_execution_are_serialised_so_seq_order_is_commit_order(
    engine: Engine,
    store: PostgresExecutionStore,  # noqa: F811
) -> None:
    org, execution = seed_execution(engine)
    finished = threading.Event()

    def second_writer() -> None:
        store.record_skipped(org, execution, ["later"])
        finished.set()

    with engine.begin() as first:
        store._emit(first, org, execution, "log", "info", "first", {})  # noqa: SLF001
        other = threading.Thread(target=second_writer)
        other.start()
        # While the first writer's transaction is open, a second writer must wait: otherwise it
        # could commit a higher seq first and a tail by seq would skip the lower one.
        assert not finished.wait(timeout=1.0)
    other.join(timeout=10)

    assert finished.is_set()
    rows = events(engine, execution)
    assert [r["message"] for r in rows] == ["first", "step later skipped"]
