"""Execution fixtures for the timeline e2e (ADR-032), written as plain rows like a worker would.

``seed_timeline_fixtures`` runs once against the throwaway database. ``emit`` (also used as a CLI
by the Playwright test) appends progress to the live Execution while the browser is watching.
"""

import datetime as dt
import json
import sys
import uuid
from typing import Any

from sqlalchemy import Connection, create_engine, text

T0 = dt.datetime(2030, 1, 1, 12, 0, tzinfo=dt.UTC)


def _at(seconds: float) -> dt.datetime:
    return T0 + dt.timedelta(seconds=seconds)


def _context(conn: Connection) -> tuple[uuid.UUID, uuid.UUID, uuid.UUID]:
    org, workflow, version = conn.execute(
        text(
            "select w.organization_id, w.id, (select id from workflow_versions v "
            "where v.workflow_id = w.id order by version_number limit 1) "
            "from workflows w where w.name = 'Email Assistant'"
        )
    ).one()
    return org, workflow, version


def _execution(
    conn: Connection, ctx: tuple[uuid.UUID, uuid.UUID, uuid.UUID], *, status: str, trigger: str,
    seconds: float | None, offset: int,
) -> uuid.UUID:  # fmt: skip
    org, workflow, version = ctx
    execution = uuid.uuid4()
    finished = None if seconds is None else _at(offset + seconds)
    conn.execute(
        text(
            "insert into workflow_executions (id, organization_id, workflow_id,"
            " workflow_version_id,"
            " trigger_type, temporal_workflow_id, status, started_at, finished_at, trace_id,"
            " created_at) values (:id, :o, :w, :v, :t, :tw, :s, :st, :fin, :trace, :c)"
        ),
        {
            "id": execution,
            "o": org,
            "w": workflow,
            "v": version,
            "t": trigger,
            "tw": f"execution-{execution}",
            "s": status,
            "st": _at(offset),
            "fin": finished,
            "trace": "0af7651916cd43dd8448eb211c80319c",
            "c": _at(offset),
        },
    )
    return execution


def _step(
    conn: Connection, org: uuid.UUID, execution: uuid.UUID, node: str, attempt: int, status: str,
    start: float | None, end: float | None, *, error: dict[str, Any] | None = None,
    details: dict[str, Any] | None = None, input_: dict[str, Any] | None = None,
    output: dict[str, Any] | None = None,
) -> None:  # fmt: skip
    conn.execute(
        text(
            "insert into execution_steps (organization_id, execution_id, node_id, attempt, status,"
            " error, details, input, output, started_at, finished_at, created_at) values (:o, :e,"
            " :n, :a, :s, cast(:err as jsonb), cast(:d as jsonb), cast(:i as jsonb),"
            " cast(:out as jsonb), :st, :fin, :cr)"
        ),
        {
            "o": org,
            "e": execution,
            "n": node,
            "a": attempt,
            "s": status,
            "err": json.dumps(error) if error else None,
            "d": json.dumps(details) if details else None,
            "i": json.dumps(input_) if input_ is not None else None,
            "out": json.dumps(output) if output is not None else None,
            "st": None if start is None else _at(start),
            "fin": None if end is None else _at(end),
            "cr": _at(start if start is not None else 0),
        },
    )


def _event(
    conn: Connection, org: uuid.UUID, execution: uuid.UUID, kind: str, message: str, *,
    node: str | None = None, attempt: int | None = None, data: dict[str, Any] | None = None,
    level: str = "info",
) -> None:  # fmt: skip
    conn.execute(
        text(
            "insert into execution_events (organization_id, execution_id, node_id, attempt, kind,"
            " level, message, data) values (:o, :e, :n, :a, :k, :l, :m, cast(:d as jsonb))"
        ),
        {
            "o": org,
            "e": execution,
            "n": node,
            "a": attempt,
            "k": kind,
            "l": level,
            "m": message,
            "d": json.dumps(data or {}),
        },
    )


def seed_timeline_fixtures(database_url: str) -> None:
    engine = create_engine(database_url)
    with engine.begin() as conn:
        ctx = _context(conn)
        org = ctx[0]
        # ADR-020 adds 'playground' to the trigger_type check; until it is merged the fixture
        # database lifts the check so the marker can be exercised.
        conn.execute(
            text(
                "do $$ declare c text; begin for c in select conname from pg_constraint where "
                "conrelid = 'workflow_executions'::regclass and conname like '%trigger_t%' loop "
                "execute 'alter table workflow_executions drop constraint ' || quote_ident(c); "
                "end loop; end $$"
            )
        )

        # 1. FAILED: a Branch (skipped path) and a Step that failed on all 3 attempts.
        failed = _execution(conn, ctx, status="FAILED", trigger="manual", seconds=9, offset=0)
        _step(conn, org, failed, "start", 1, "COMPLETED", 0, 1, output={"ok": True})
        _step(conn, org, failed, "branch", 1, "COMPLETED", 1, 2,
              details={"branch": "left"}, output={"taken": "left"})  # fmt: skip
        _step(conn, org, failed, "left", 1, "COMPLETED", 2, 3)
        _step(conn, org, failed, "right", 1, "SKIPPED", None, None,
              details={"skip_reason": "branch not taken"})  # fmt: skip
        payload = {
            "html": "<script>window.__pwned = 1</script>",
            "md": "**x** [l](https://e.example)",
        }
        for attempt in (1, 2, 3):
            _step(conn, org, failed, "fetch", attempt, "FAILED", 3 + attempt, 4 + attempt,
                  error={"type": "ActivityFailed", "message": f"upstream down (attempt {attempt})"},
                  input_=payload if attempt == 3 else {"attempt": attempt},
                  output={"big": "é" * 40_000} if attempt == 3 else None)  # fmt: skip

        # 2. COMPLETED playground run: a Tool call that would have been made.
        play = _execution(conn, ctx, status="COMPLETED", trigger="playground", seconds=3, offset=20)
        _step(conn, org, play, "agent", 1, "COMPLETED", 20, 23, input_={"q": "cats"},
              output={"answer": "no result: the call was not executed"},
              details={"model": "gpt-test", "prompt_tokens": 12, "completion_tokens": 4,
                       "llm_calls": 1, "estimated_cost_usd": "0.0002",
                       "tool_calls": [{"name": "web.search", "arguments": {"q": "cats"},
                                       "would_have_called": True}]})  # fmt: skip

        # 3. WAITING_APPROVAL.
        waiting = _execution(
            conn, ctx, status="WAITING_APPROVAL", trigger="manual", seconds=None, offset=30
        )
        _step(conn, org, waiting, "start", 1, "COMPLETED", 30, 31)
        _step(conn, org, waiting, "send_email", 1, "WAITING_APPROVAL", 31, None)

        # 4. A long Execution for virtualisation: 400 completed Steps.
        big = _execution(conn, ctx, status="COMPLETED", trigger="manual", seconds=400, offset=40)
        for i in range(400):
            _step(conn, org, big, f"step-{i:04d}", 1, "COMPLETED", 40 + i, 41 + i)

        # 5. LIVE: RUNNING, one Step done, one running. The test appends the rest.
        live = _execution(conn, ctx, status="RUNNING", trigger="manual", seconds=None, offset=500)
        _step(conn, org, live, "first", 1, "COMPLETED", 500, 501)
        _step(conn, org, live, "second", 1, "RUNNING", 501, None)
        _event(conn, org, live, "execution.status", "execution running",
               data={"status": "RUNNING"})  # fmt: skip
        _event(conn, org, live, "step.status", "step first completed", node="first", attempt=1,
               data={"status": "COMPLETED"})  # fmt: skip
        _event(conn, org, live, "step.status", "step second running", node="second", attempt=1,
               data={"status": "RUNNING"})  # fmt: skip
    engine.dispose()


def emit(database_url: str, action: str, node: str = "") -> None:
    """Append progress to the live Execution: ``start NODE``, ``done NODE`` or ``finish``."""
    engine = create_engine(database_url)
    with engine.begin() as conn:
        ctx = _context(conn)
        org = ctx[0]
        live = conn.execute(
            text(
                "select id from workflow_executions where organization_id = :o and status = "
                "'RUNNING' order by created_at desc limit 1"
            ),
            {"o": org},
        ).scalar_one()
        if action == "start":
            _step(conn, org, live, node, 1, "RUNNING", 510, None)
            _event(conn, org, live, "step.status", f"step {node} running", node=node, attempt=1,
                   data={"status": "RUNNING"})  # fmt: skip
        elif action == "done":
            conn.execute(
                text(
                    "update execution_steps set status = 'COMPLETED', finished_at = :f where "
                    "execution_id = :e and node_id = :n"
                ),
                {"f": _at(520), "e": live, "n": node},
            )
            _event(conn, org, live, "step.status", f"step {node} completed", node=node, attempt=1,
                   data={"status": "COMPLETED"})  # fmt: skip
        elif action == "finish":
            conn.execute(
                text(
                    "update workflow_executions set status = 'COMPLETED', finished_at = :f "
                    "where id = :e"
                ),
                {"f": _at(530), "e": live},
            )
            _event(conn, org, live, "execution.status", "execution completed",
                   data={"status": "COMPLETED"})  # fmt: skip
        else:
            raise SystemExit(f"unknown action {action!r}")
    engine.dispose()


if __name__ == "__main__":
    # python timeline_fixtures.py <file with the database url> <action> [node]
    url = open(sys.argv[1]).read().strip()  # noqa: SIM115, PTH123
    emit(url, sys.argv[2], sys.argv[3] if len(sys.argv) > 3 else "")
