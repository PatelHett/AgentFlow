"""ADR-012 x ADR-016/017 end to end: the LLM tokens and cost of an ``email.summarize`` step are
recorded as the step's usage and count towards the organization's usage totals and token quota.

The real workflow and activities on the real migrated Postgres, mock mail connector and mock LLM.
"""

import datetime as dt
import uuid
from decimal import Decimal
from typing import Any

import pytest
from execution_support import edge, graph, node, trigger
from persistence.test_execution_persistence import Seeded  # noqa: F401
from persistence.test_tool_persistence import World
from pg_fixtures import engine, store, throwaway_database  # noqa: F401
from sqlalchemy import Engine, text
from sqlalchemy.orm import Session
from temporalio.contrib.pydantic import pydantic_data_converter
from temporalio.testing import WorkflowEnvironment
from temporalio.worker import Worker

from agentflow_execution import ExecutionResult, start_execution, workflow_id_for
from agentflow_execution.quota import TOKENS
from agentflow_integrations import MockMailConnector
from agentflow_llm import MockProvider
from agentflow_tools import (
    BuiltinDependencies,
    ToolRunner,
    default_tool_registry,
)
from app.services.errors import QuotaExceededError
from app.services.quotas import QuotaService
from worker.postgres_store import PostgresExecutionStore
from worker.registry import default_registry
from worker.runtime import build_worker
from worker.tool_adapters import (
    PostgresAuditSink,
    PostgresConnectionResolver,
    PostgresIdempotencyStore,
    PostgresToolPermissions,
)

pytestmark = pytest.mark.anyio


async def _run_summary_workflow(
    world: World, store: PostgresExecutionStore, llm: MockProvider, messages: int
) -> tuple[Any, ExecutionResult]:
    mail = MockMailConnector(newest_first=True)
    for n in range(1, messages + 1):
        mail.add_message(f"m{n}", text=f"body of mail {n}", subject=f"Subject {n}")
    for tool in ("email.search", "email.summarize"):
        world.grant(world.org_a, tool)
    connection = world.connection(world.org_a)
    runner = ToolRunner(
        default_tool_registry(BuiltinDependencies(llm_provider=lambda: llm)),
        PostgresToolPermissions(world.engine),
        PostgresAuditSink(world.engine),
        idempotency=PostgresIdempotencyStore(world.engine),
        connections=PostgresConnectionResolver(world.engine, world.cipher, {"mock": mail}),
    )
    definition = graph(
        [
            trigger(),
            node(
                "search",
                "action.tool",
                {
                    "tool": "email.search",
                    "arguments": {"limit": messages},
                    "connection_id": str(connection),
                },
            ),
            node(
                "summarize",
                "action.tool",
                {"tool": "email.summarize", "arguments": {"messages": {"expr": "messages"}}},
                timeout_seconds=60,
            ),
        ],
        [edge("start", "search"), edge("search", "summarize")],
    )
    request = Seeded(world.engine).execution(definition, org=world.org_a)
    with world.engine.begin() as conn:  # ADR-033: the person who connected the mailbox runs it
        conn.execute(
            text("update workflow_executions set created_by_id = :u where id = :e"),
            {"u": world.user, "e": request.execution_id},
        )
    async with await WorkflowEnvironment.start_time_skipping(
        data_converter=pydantic_data_converter
    ) as env:
        queue = f"tool-usage-{uuid.uuid4().hex}"
        worker: Worker = build_worker(
            env.client, queue, store, default_registry(lambda: llm, tools=runner), tools=runner
        )
        async with worker:
            await start_execution(env.client, request, task_queue=queue)
            result: ExecutionResult = await env.client.get_workflow_handle(
                workflow_id_for(request.execution_id), result_type=ExecutionResult
            ).result()
    return request, result


@pytest.fixture
def world(engine: Engine) -> World:
    return World(engine)


async def test_summarize_tokens_and_cost_reach_step_usage_org_totals_and_quota(
    world: World, store: PostgresExecutionStore, engine: Engine
) -> None:
    llm = MockProvider()
    for n in (1, 2):
        llm.enqueue(f'{{"summary": "summary {n}"}}', prompt_tokens=60_000, completion_tokens=100)

    request, result = await _run_summary_workflow(world, store, llm, messages=2)

    assert result.status == "COMPLETED"
    seeded = Seeded(engine)
    step = seeded.row(
        "select details from execution_steps where execution_id = :e and node_id = 'summarize'",
        e=request.execution_id,
    )["details"]
    assert step["llm_calls"] == 2
    assert step["prompt_tokens"] == 120_000
    assert step["completion_tokens"] == 200
    assert Decimal(step["estimated_cost_usd"]) == Decimal(0)  # the mock provider has no price
    search = seeded.row(
        "select details from execution_steps where execution_id = :e and node_id = 'search'",
        e=request.execution_id,
    )["details"]
    assert "prompt_tokens" not in search  # a step without an LLM call reports no usage

    with Session(engine) as session:
        quotas = QuotaService(session, world.org_a, lambda: dt.datetime.now(dt.UTC))
        tokens = next(m for m in quotas.snapshot().metrics if m.resource == TOKENS)
        assert tokens.used == 120_200  # organization usage total includes the tool step
        assert tokens.exceeded  # and the free plan's 100 000 token budget is used up
        with pytest.raises(QuotaExceededError):
            quotas.admit_execution()


async def test_a_summarization_cost_is_shown_in_the_executions_step_usage(
    world: World, store: PostgresExecutionStore, engine: Engine
) -> None:
    llm = MockProvider()
    llm.enqueue('{"summary": "s"}', prompt_tokens=10, completion_tokens=5)

    request, _ = await _run_summary_workflow(world, store, llm, messages=1)

    events = Seeded(engine).rows(
        "select data from execution_events where execution_id = :e and node_id = 'summarize' "
        "and kind = 'step.status' and data->>'status' = 'COMPLETED'",
        e=request.execution_id,
    )
    assert events[0]["data"]["usage"]["prompt_tokens"] == 10
    assert events[0]["data"]["usage"]["completion_tokens"] == 5
