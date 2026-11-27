"""Seam 3: execution and step state is persisted in Postgres through activities.

Runs the real workflow (time-skipping Temporal) with the Postgres adapter on the real migrated
schema, then reads the rows back with plain SQL.
"""

import asyncio
import json
import uuid
from datetime import timedelta
from typing import Any

import pytest
from db_support import Builder
from execution_support import edge, graph, linear, node, trigger
from pg_fixtures import engine, store, throwaway_database  # noqa: F401
from sqlalchemy import Engine, text
from sqlalchemy.orm import Session
from temporalio.client import WorkflowFailureError
from temporalio.contrib.pydantic import pydantic_data_converter
from temporalio.testing import WorkflowEnvironment
from temporalio.worker import Worker

from agentflow_execution import (
    ExecutionRequest,
    ExecutionResult,
    ExecutionStatus,
    start_execution,
    workflow_id_for,
)
from agentflow_llm import MockProvider
from worker.errors import ExecutionNotFoundError
from worker.postgres_store import PostgresExecutionStore
from worker.reconcile import reconcile_open_executions
from worker.registry import NodeContext, NodeRegistry, NodeResult, default_registry
from worker.runtime import build_worker
from worker.store import StepStatus

pytestmark = pytest.mark.anyio


class Seeded:
    """Creates the organization/workflow/version/execution rows an execution run needs."""

    def __init__(self, engine: Engine) -> None:
        self.engine = engine

    def execution(
        self, definition: dict[str, Any], *, org: uuid.UUID | None = None
    ) -> ExecutionRequest:
        with Session(self.engine) as session:
            build = Builder(session)
            org = (
                org
                or session.execute(
                    text("insert into organizations (name, slug) values (:s, :s) returning id"),
                    {"s": f"org-{uuid.uuid4().hex[:12]}"},
                ).scalar_one()
            )
            workflow = build.workflow(org, build.project(org, uuid.uuid4().hex), uuid.uuid4().hex)
            version = session.execute(
                text(
                    "insert into workflow_versions "
                    "(organization_id, workflow_id, version_number, definition) "
                    "values (:o, :w, 1, cast(:d as jsonb)) returning id"
                ),
                {"o": org, "w": workflow, "d": json.dumps(definition)},
            ).scalar_one()
            execution = build.execution(org, workflow, version)
            session.execute(
                text("update workflow_executions set temporal_workflow_id = :t where id = :e"),
                {"t": workflow_id_for(execution), "e": execution},
            )
            session.commit()
        return ExecutionRequest(
            organization_id=org,
            execution_id=execution,
            workflow_id=workflow,
            workflow_version_id=version,
            trigger_input={"n": 3},
        )

    def row(self, sql: str, **params: object) -> Any:  # noqa: ANN401
        with self.engine.connect() as conn:
            return conn.execute(text(sql), params).mappings().one()

    def rows(self, sql: str, **params: object) -> list[Any]:
        with self.engine.connect() as conn:
            return list(conn.execute(text(sql), params).mappings().all())


@pytest.fixture
def seeded(engine: Engine) -> Seeded:
    return Seeded(engine)


async def run_to_completion(
    store: PostgresExecutionStore, registry: NodeRegistry, request: ExecutionRequest
) -> ExecutionResult | None:
    async with await WorkflowEnvironment.start_time_skipping(
        data_converter=pydantic_data_converter
    ) as env:
        queue = f"persist-{uuid.uuid4().hex}"
        worker: Worker = build_worker(env.client, queue, store, registry)
        async with worker:
            await start_execution(env.client, request, task_queue=queue)
            handle = env.client.get_workflow_handle(
                workflow_id_for(request.execution_id), result_type=ExecutionResult
            )
            try:
                result: ExecutionResult = await handle.result()
            except WorkflowFailureError:
                return None
            return result


async def test_run_and_step_statuses_are_written_to_postgres(
    seeded: Seeded, store: PostgresExecutionStore
) -> None:
    definition = graph(
        [
            trigger(),
            node("double", "action.transform", {"expression": "input.n * 2"}),
            node("big", "condition.branch", {"expression": "value > 5"}),
            node("yes", "action.transform", {"expression": "value + 1"}),
            node("no", "action.transform", {"expression": "value - 1"}),
        ],
        [
            edge("start", "double"),
            edge("double", "big"),
            edge("big", "yes", "true"),
            edge("big", "no", "false"),
        ],
    )
    request = seeded.execution(definition)

    result = await run_to_completion(store, default_registry(MockProvider), request)

    assert result is not None
    run = seeded.row("select * from workflow_executions where id = :e", e=request.execution_id)
    assert run["status"] == "COMPLETED"
    assert run["output"] == {"yes": {"value": 7}}
    assert run["error"] is None
    assert run["temporal_run_id"]
    assert run["started_at"] is not None and run["finished_at"] >= run["started_at"]
    steps = {
        r["node_id"]: r
        for r in seeded.rows(
            "select * from execution_steps where execution_id = :e", e=request.execution_id
        )
    }
    assert {k: v["status"] for k, v in steps.items()} == {
        "start": "COMPLETED",
        "double": "COMPLETED",
        "big": "COMPLETED",
        "yes": "COMPLETED",
        "no": "SKIPPED",
    }
    assert steps["double"]["input"] == {"input": {"n": 3}, "upstream": {"start": {"n": 3}}}
    assert steps["double"]["output"] == {"value": 6}
    assert steps["big"]["details"] == {"branch": "true"}
    assert all(r["organization_id"] == request.organization_id for r in steps.values())


async def test_failed_attempts_and_the_final_error_are_persisted(
    seeded: Seeded, store: PostgresExecutionStore
) -> None:
    calls = 0

    async def always_fails(ctx: NodeContext) -> NodeResult:
        nonlocal calls
        calls += 1
        raise ConnectionError("upstream down")

    registry = default_registry(MockProvider)
    registry.register("action.transform", always_fails)
    request = seeded.execution(
        linear(node("flaky", "action.transform", {"expression": "1"}, max_attempts=2))
    )

    result = await run_to_completion(store, registry, request)

    assert result is None and calls == 2
    run = seeded.row("select * from workflow_executions where id = :e", e=request.execution_id)
    assert run["status"] == "FAILED"
    assert run["error"]["type"] == "ActivityFailed"
    assert run["finished_at"] is not None
    attempts = seeded.rows(
        "select attempt, status, error from execution_steps "
        "where execution_id = :e and node_id = 'flaky' order by attempt",
        e=request.execution_id,
    )
    assert [(a["attempt"], a["status"]) for a in attempts] == [(1, "FAILED"), (2, "FAILED")]
    assert "upstream down" in attempts[0]["error"]["message"]


async def test_the_organizations_connections_are_part_of_revalidation(
    seeded: Seeded, store: PostgresExecutionStore, engine: Engine
) -> None:
    provider = MockProvider()
    provider.enqueue('{"action": "final", "output": {"ok": true}}')
    base = seeded.execution(linear(node("ask", "agent.llm", {"prompt": "hi"})))
    with Session(engine) as session:
        build = Builder(session)
        owner = build.user()
        build.member(base.organization_id, owner)
        connection = build.connection(base.organization_id, owner)
        session.execute(
            text("update integration_connections set scopes = '[\"llm.invoke\"]' where id = :c"),
            {"c": connection},
        )
        session.commit()
    granted = seeded.execution(
        linear(node("ask", "agent.llm", {"prompt": "hi", "connection_id": str(connection)})),
        org=base.organization_id,
    )
    unknown = seeded.execution(
        linear(node("ask", "agent.llm", {"prompt": "hi", "connection_id": str(uuid.uuid4())})),
        org=base.organization_id,
    )
    with Session(engine) as session:  # ADR-033: the owner started the run, so it acts as them
        session.execute(
            text("update workflow_executions set created_by_id = :u where id = :e"),
            {"u": owner, "e": granted.execution_id},
        )
        session.commit()

    ok = await run_to_completion(store, default_registry(lambda: provider), granted)
    refused = await run_to_completion(store, default_registry(lambda: provider), unknown)

    assert ok is not None and ok.status == ExecutionStatus.COMPLETED
    assert refused is None
    run = seeded.row(
        "select status, error from workflow_executions where id = :e", e=unknown.execution_id
    )
    assert run["status"] == "FAILED" and run["error"]["type"] == "WorkflowInvalid"


async def test_duplicate_deliveries_never_regress_or_overwrite_state(
    seeded: Seeded, store: PostgresExecutionStore
) -> None:
    request = seeded.execution(linear(node("a", "action.transform", {"expression": "1"})))
    org, execution = request.organization_id, request.execution_id

    assert store.mark_running(org, execution, "run-1") == ExecutionStatus.RUNNING
    assert store.mark_running(org, execution, "run-1") == ExecutionStatus.RUNNING
    store.begin_step(org, execution, "a", 1, {"x": 1})
    store.begin_step(org, execution, "a", 1, {"x": 1})
    store.complete_step(org, execution, "a", 1, {"value": 1}, None)
    store.begin_step(org, execution, "a", 1, {"x": 1})  # late duplicate: must not reopen it
    stored = store.completed_step(org, execution, "a")
    assert stored is not None and stored.output == {"value": 1}
    first = store.finish_execution(org, execution, ExecutionStatus.COMPLETED, {"a": 1}, None)
    second = store.finish_execution(org, execution, ExecutionStatus.FAILED, None, {"type": "X"})
    assert (first, second) == (ExecutionStatus.COMPLETED, ExecutionStatus.COMPLETED)
    assert store.mark_running(org, execution, "run-2") == ExecutionStatus.COMPLETED
    run = seeded.row("select * from workflow_executions where id = :e", e=execution)
    assert (run["status"], run["output"], run["error"]) == ("COMPLETED", {"a": 1}, None)
    assert (
        seeded.row(
            "select count(*) as n from execution_steps where execution_id = :e", e=execution
        )["n"]
        == 1
    )
    assert (
        seeded.row("select status from execution_steps where execution_id = :e", e=execution)[
            "status"
        ]
        == StepStatus.COMPLETED.value
    )


async def test_state_is_scoped_to_the_organization(
    seeded: Seeded, store: PostgresExecutionStore
) -> None:
    request = seeded.execution(linear(node("a", "action.transform", {"expression": "1"})))
    other_org = uuid.uuid4()

    with pytest.raises(ExecutionNotFoundError):
        store.mark_running(other_org, request.execution_id, "run-x")
    assert store.load_version(other_org, request.workflow_id, request.workflow_version_id) is None
    assert store.completed_step(other_org, request.execution_id, "a") is None
    run = seeded.row("select status from workflow_executions where id = :e", e=request.execution_id)
    assert run["status"] == "PENDING"


async def test_status_vocabulary_matches_the_database_constraints() -> None:
    from app.models.enums import ExecutionStatus as DbExecutionStatus
    from app.models.enums import StepStatus as DbStepStatus

    assert {s.value for s in ExecutionStatus} == {s.value for s in DbExecutionStatus}
    assert {s.value for s in StepStatus} == {s.value for s in DbStepStatus}


# --- ADR-016: structured events, trace ids, redaction, usage ------------------------------------

TRACE = "0af7651916cd43dd8448eb211c80319c"


def with_trace(seeded: Seeded, request: ExecutionRequest) -> ExecutionRequest:
    with seeded.engine.begin() as conn:
        conn.execute(
            text("update workflow_executions set trace_id = :t where id = :e"),
            {"t": TRACE, "e": request.execution_id},
        )
    return request.model_copy(update={"trace_id": TRACE})


def events_of(seeded: Seeded, request: ExecutionRequest) -> list[Any]:
    return seeded.rows(
        "select * from execution_events where execution_id = :e order by seq",
        e=request.execution_id,
    )


async def test_status_changes_and_attempts_are_recorded_as_ordered_events_with_the_trace_id(
    seeded: Seeded, store: PostgresExecutionStore
) -> None:
    async def always_fails(ctx: NodeContext) -> NodeResult:
        raise ConnectionError("upstream down")

    registry = default_registry(MockProvider)
    registry.register("action.transform", always_fails)
    request = with_trace(
        seeded,
        seeded.execution(
            linear(node("flaky", "action.transform", {"expression": "1"}, max_attempts=2))
        ),
    )

    await run_to_completion(store, registry, request)

    events = events_of(seeded, request)
    summary = [(e["kind"], e["node_id"], e["attempt"], e["data"]["status"]) for e in events]
    assert summary == [
        ("execution.status", None, None, "RUNNING"),
        ("step.status", "start", 1, "RUNNING"),
        ("step.status", "start", 1, "COMPLETED"),
        ("step.status", "flaky", 1, "RUNNING"),
        ("step.status", "flaky", 1, "FAILED"),
        ("step.status", "flaky", 2, "RUNNING"),
        ("step.status", "flaky", 2, "FAILED"),
        ("execution.status", None, None, "FAILED"),
    ]
    failed = [e for e in events if e["data"]["status"] == "FAILED" and e["node_id"] == "flaky"]
    assert [e["level"] for e in failed] == ["error", "error"]
    assert "upstream down" in failed[0]["message"]
    assert {e["trace_id"] for e in events} == {TRACE}
    assert all(e["organization_id"] == request.organization_id for e in events)
    assert [e["seq"] for e in events] == sorted(e["seq"] for e in events)


async def test_secrets_in_failure_reasons_are_redacted_before_they_are_stored(
    seeded: Seeded, store: PostgresExecutionStore
) -> None:
    async def leaks(ctx: NodeContext) -> NodeResult:
        raise RuntimeError("401 for https://u:pa55word@api.example/x?access_token=tok123")

    registry = default_registry(MockProvider)
    registry.register("action.transform", leaks)
    request = with_trace(
        seeded, seeded.execution(linear(node("t", "action.transform", {"expression": "1"})))
    )

    await run_to_completion(store, registry, request)

    stored = json.dumps(
        {
            "run": seeded.row(
                "select error from workflow_executions where id = :e", e=request.execution_id
            )["error"],
            "steps": [
                r["error"]
                for r in seeded.rows(
                    "select error from execution_steps where execution_id = :e",
                    e=request.execution_id,
                )
            ],
            "events": [[e["message"], e["data"]] for e in events_of(seeded, request)],
        }
    )
    assert "pa55word" not in stored and "tok123" not in stored
    assert "401 for" in stored


async def test_agent_usage_cost_and_llm_correlation_ids_are_attached_to_the_step(
    seeded: Seeded, store: PostgresExecutionStore
) -> None:
    provider = MockProvider()
    provider.enqueue(
        '{"action": "final", "output": {"ok": true}}', prompt_tokens=11, completion_tokens=4
    )
    request = with_trace(
        seeded, seeded.execution(linear(node("ask", "agent.llm", {"prompt": "hi"})))
    )

    await run_to_completion(store, default_registry(lambda: provider), request)

    step = seeded.row(
        "select details from execution_steps where execution_id = :e and node_id = 'ask'",
        e=request.execution_id,
    )
    details = step["details"]
    assert (details["prompt_tokens"], details["completion_tokens"]) == (11, 4)
    assert details["estimated_cost_usd"] == "0"
    assert details["trace_id"] == TRACE
    assert [c.split(":")[0] for c in details["llm_correlation_ids"]] == [TRACE]
    assert provider.requests[0].correlation_id == details["llm_correlation_ids"][0]
    done = [
        e
        for e in events_of(seeded, request)
        if e["node_id"] == "ask" and e["data"]["status"] == "COMPLETED"
    ]
    assert done[0]["data"]["usage"]["prompt_tokens"] == 11


async def test_a_terminated_workflow_is_reconciled_to_failed_in_postgres(
    seeded: Seeded, store: PostgresExecutionStore
) -> None:
    async def hang(ctx: NodeContext) -> NodeResult:
        await asyncio.sleep(3600)
        return NodeResult(output={})

    registry = default_registry(MockProvider)
    registry.register("action.transform", hang)
    request = seeded.execution(linear(node("slow", "action.transform", {"expression": "1"})))
    async with await WorkflowEnvironment.start_time_skipping(
        data_converter=pydantic_data_converter
    ) as env:
        queue = f"reconcile-{uuid.uuid4().hex}"
        async with build_worker(env.client, queue, store, registry):
            await start_execution(env.client, request, task_queue=queue)
            handle = env.client.get_workflow_handle(workflow_id_for(request.execution_id))
            for _ in range(100):
                steps = seeded.rows(
                    "select 1 from execution_steps where execution_id = :e and node_id = 'slow'",
                    e=request.execution_id,
                )
                if steps:
                    break
                await asyncio.sleep(0.05)
            await handle.terminate("operator terminated it")
            stuck = seeded.row(
                "select status from workflow_executions where id = :e", e=request.execution_id
            )
            assert stuck["status"] == "RUNNING"

            done = await reconcile_open_executions(store, env.client, grace=timedelta(0))

    assert request.execution_id in [r.execution_id for r in done]  # other tests' rows too
    run = seeded.row("select * from workflow_executions where id = :e", e=request.execution_id)
    assert run["status"] == "FAILED"
    assert run["error"]["type"] == "ExecutionTerminated"
    assert run["finished_at"] is not None
    step = seeded.row(
        "select status, error from execution_steps where execution_id = :e and node_id = 'slow'",
        e=request.execution_id,
    )
    assert step["status"] == "FAILED"
    events = seeded.rows(
        "select message from execution_events where execution_id = :e", e=request.execution_id
    )
    assert any("failed" in row["message"] for row in events)


async def test_a_failed_agent_step_records_the_usage_of_the_calls_it_made(
    seeded: Seeded,
    store: PostgresExecutionStore,  # noqa: F811
) -> None:
    provider = MockProvider()
    # One paid LLM call, then the agent asks for a tool it may not use: the step fails.
    provider.enqueue(
        '{"action": "tool", "tool": "gmail.send", "arguments": {}}',
        prompt_tokens=11,
        completion_tokens=4,
    )
    request = with_trace(
        seeded, seeded.execution(linear(node("ask", "agent.llm", {"prompt": "hi"})))
    )

    await run_to_completion(store, default_registry(lambda: provider), request)

    step = seeded.row(
        "select status, details from execution_steps where execution_id = :e and node_id = 'ask'",
        e=request.execution_id,
    )
    assert step["status"] == "FAILED"
    details = step["details"]
    assert (details["llm_calls"], details["prompt_tokens"], details["completion_tokens"]) == (
        1,
        11,
        4,
    )
    assert details["trace_id"] == TRACE
    failed = [
        e
        for e in events_of(seeded, request)
        if e["node_id"] == "ask" and e["data"]["status"] == "FAILED"
    ]
    assert failed[0]["data"]["usage"]["prompt_tokens"] == 11


async def test_evaluation_attempts_are_checkpointed_and_survive_a_temporal_retry(
    seeded: Seeded, store: PostgresExecutionStore
) -> None:
    """ADR-027: ``execution_steps.attempt`` keeps numbering Temporal retries; the Evaluator loop's
    attempts live in ``details.evaluation`` of the row that made them and a retry reads them."""
    request = seeded.execution(linear(node("a", "agent.run", {"agent_version_id": "x"})))
    org, execution = request.organization_id, request.execution_id
    store.mark_running(org, execution, "run-1")
    assert store.recorded_evaluation(org, execution, "a") is None

    store.begin_step(org, execution, "a", 1, {})
    one: dict[str, Any] = {
        "outcome": "running",
        "attempts": [{"attempt": 1, "phase": "generation", "output": {"x": 1}}],
    }
    store.checkpoint_evaluation(org, execution, "a", 1, one)
    store.checkpoint_evaluation(org, execution, "a", 1, {**one, "attempts": one["attempts"] * 2})
    store.close_open_steps(org, execution, "a", StepStatus.FAILED, {"type": "AttemptAbandoned"})
    store.begin_step(org, execution, "a", 2, {})  # the Temporal retry: a second row, same node

    recorded = store.recorded_evaluation(org, execution, "a")
    assert recorded is not None and len(recorded["attempts"]) == 2
    rows = seeded.rows(
        "select attempt, status from execution_steps where execution_id = :e order by attempt",
        e=execution,
    )
    assert [(r["attempt"], r["status"]) for r in rows] == [(1, "FAILED"), (2, "RUNNING")]
    store.complete_step(org, execution, "a", 2, {"ok": True}, None)
    store.checkpoint_evaluation(org, execution, "a", 2, one)  # a completed row is never rewritten
    done = seeded.row(
        "select details from execution_steps where execution_id = :e and attempt = 2",
        e=execution,
    )
    assert done["details"] is None
