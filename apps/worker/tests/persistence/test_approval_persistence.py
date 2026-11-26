"""Seams 3 and 4 (ADR-014) against the real migrated Postgres.

The real workflow with the Postgres adapter: request rows, execution status, events, audit
entries. The Postgres approval verifier: an expired, used, unapproved or mis-bound grant never
verifies.
"""

import asyncio
import uuid
from typing import Any

import pytest
from execution_support import linear, node
from persistence.test_execution_persistence import Seeded  # noqa: F401
from pg_fixtures import engine, store, throwaway_database  # noqa: F401
from sqlalchemy import Engine, text
from sqlalchemy.orm import Session
from temporalio.client import WorkflowFailureError
from temporalio.contrib.pydantic import pydantic_data_converter
from temporalio.testing import WorkflowEnvironment
from temporalio.worker import Worker

from agentflow_execution import (
    ApprovalStatus,
    ExecutionResult,
    approval_decided_signal,
    signal_execution,
    start_execution,
    workflow_id_for,
)
from agentflow_llm import MockProvider
from agentflow_tools import ApprovalGrant, approval_arguments
from worker.approvals import ApprovalNeeded
from worker.postgres_store import PostgresExecutionStore
from worker.registry import default_registry
from worker.runtime import build_worker
from worker.tool_adapters import PostgresApprovalVerifier

pytestmark = pytest.mark.anyio


@pytest.fixture
def seeded(engine: Engine) -> Any:  # noqa: ANN401
    return Seeded(engine)


def new_user(engine: Engine) -> uuid.UUID:
    with Session(engine) as session:
        user = session.execute(
            text("insert into users (email, display_name) values (:e, 'Approver') returning id"),
            {"e": f"approver-{uuid.uuid4().hex}@example.com"},
        ).scalar_one()
        session.commit()
    return uuid.UUID(str(user))


def approval_row(engine: Engine, request_id: uuid.UUID) -> Any:  # noqa: ANN401
    with engine.connect() as conn:
        return (
            conn.execute(text("select * from approval_requests where id = :i"), {"i": request_id})
            .mappings()
            .one()
        )


async def wait_for_request(engine: Engine, execution_id: uuid.UUID) -> uuid.UUID:
    for _ in range(300):
        with engine.connect() as conn:
            found = conn.execute(
                text("select id from approval_requests where execution_id = :e"),
                {"e": execution_id},
            ).scalar_one_or_none()
        if found is not None:
            return uuid.UUID(str(found))
        await asyncio.sleep(0.02)
    raise AssertionError("no approval request row")


async def test_the_request_audit_and_status_are_written_and_a_decision_resumes_the_run(
    seeded: Any,
    store: PostgresExecutionStore,
    engine: Engine,  # noqa: ANN401
) -> None:
    approver = new_user(engine)
    request = seeded.execution(
        linear(
            node("ask", "approval.human", {"prompt": "Send it?"}),
            node("after", "action.transform", {"expression": "input.n * 2"}),
        )
    )
    async with await WorkflowEnvironment.start_time_skipping(
        data_converter=pydantic_data_converter
    ) as env:
        queue = f"approval-persist-{uuid.uuid4().hex}"
        worker: Worker = build_worker(
            env.client, queue, store, default_registry(lambda: MockProvider())
        )
        async with worker:
            await start_execution(env.client, request, task_queue=queue)
            request_id = await wait_for_request(engine, request.execution_id)

            waiting = seeded.row(
                "select status from workflow_executions where id = :e", e=request.execution_id
            )
            assert waiting["status"] == "WAITING_APPROVAL"
            row = approval_row(engine, request_id)
            assert row["status"] == "pending"
            assert row["requested_action"]["prompt"] == "Send it?"
            assert row["expires_at"] > row["created_at"]

            with engine.begin() as conn:  # what the API does when a person approves
                conn.execute(
                    text(
                        "update approval_requests set status = 'approved', decided_by_id = :u, "
                        "decided_at = now() where id = :i"
                    ),
                    {"u": approver, "i": request_id},
                )
            await signal_execution(
                env.client,
                workflow_id_for(request.execution_id),
                approval_decided_signal(request_id, ApprovalStatus.APPROVED),
            )
            result: ExecutionResult = await env.client.get_workflow_handle(
                workflow_id_for(request.execution_id), result_type=ExecutionResult
            ).result()

    assert result.output == {"after": {"value": 6}}
    audit = seeded.rows(
        "select action, actor_type, resource_id, details from audit_logs "
        "where organization_id = :o and resource_type = 'approval_request' order by created_at",
        o=request.organization_id,
    )
    assert [a["action"] for a in audit] == ["approval.requested"]
    assert audit[0]["actor_type"] == "system"
    assert audit[0]["resource_id"] == request_id
    events = seeded.rows(
        "select data->>'status' as status from execution_events "
        "where execution_id = :e and kind = 'execution.status' order by seq",
        e=request.execution_id,
    )
    assert [e["status"] for e in events] == [
        "RUNNING",
        "WAITING_APPROVAL",
        "RUNNING",
        "COMPLETED",
    ]


async def test_expiry_is_recorded_audited_and_the_run_fails_without_the_guarded_step(
    seeded: Any,
    store: PostgresExecutionStore,
    engine: Engine,  # noqa: ANN401
) -> None:
    request = seeded.execution(
        linear(
            node("ask", "approval.human", {"prompt": "Send it?"}),
            node("after", "action.transform", {"expression": "1"}),
        )
    )
    async with await WorkflowEnvironment.start_time_skipping(
        data_converter=pydantic_data_converter
    ) as env:
        queue = f"approval-expiry-{uuid.uuid4().hex}"
        worker: Worker = build_worker(
            env.client,
            queue,
            store,
            default_registry(lambda: MockProvider()),
            approval_ttl_seconds=900,
        )
        async with worker:
            await start_execution(env.client, request, task_queue=queue)
            request_id = await wait_for_request(engine, request.execution_id)
            await env.sleep(2000)
            with pytest.raises(WorkflowFailureError):
                await env.client.get_workflow_handle(workflow_id_for(request.execution_id)).result()

    row = approval_row(engine, request_id)
    assert row["status"] == "expired"
    assert row["decided_at"] is not None
    assert row["decided_by_id"] is None
    execution = seeded.row(
        "select status, error from workflow_executions where id = :e", e=request.execution_id
    )
    assert (execution["status"], execution["error"]["type"]) == ("FAILED", "ApprovalExpired")
    steps = {
        r["node_id"]
        for r in seeded.rows(
            "select node_id from execution_steps where execution_id = :e", e=request.execution_id
        )
    }
    assert steps == {"start", "ask"}
    actions = [
        a["action"]
        for a in seeded.rows(
            "select action from audit_logs where resource_id = :i order by created_at",
            i=request_id,
        )
    ]
    assert actions == ["approval.requested", "approval.expired"]


class Grants:
    """An approved request for ``mail.send`` plus helpers to make it wrong in one way."""

    def __init__(self, seeded: Any, engine: Engine) -> None:  # noqa: ANN401
        self.engine = engine
        self.request = seeded.execution(linear(node("n", "action.transform", {"expression": "1"})))
        self.org = self.request.organization_id
        self.execution = self.request.execution_id
        self.approver = new_user(engine)

    def make(
        self,
        *,
        status: str = "approved",
        expires_seconds: int = 86400,
        tool: str = "mail.send",
        digest: str = "d" * 64,
        node_id: str | None = None,
    ) -> uuid.UUID:
        with self.engine.begin() as conn:
            request_id = conn.execute(
                text(
                    "insert into approval_requests (organization_id, execution_id, node_id, "
                    "requested_action, expires_at, tool_name, arguments_digest, created_at) "
                    'values (:o, :e, :n, cast(\'{"kind":"tool_call"}\' as jsonb), '
                    "now() + make_interval(secs => :x), :t, :d, "
                    "now() - interval '2 days') returning id"
                ),
                {
                    "o": self.org,
                    "e": self.execution,
                    "n": node_id or f"n{uuid.uuid4().hex[:6]}",
                    "t": tool,
                    "d": digest,
                    "x": expires_seconds,
                },
            ).scalar_one()
            if status != "pending":
                conn.execute(
                    text(
                        "update approval_requests set status = :s, decided_at = now() - "
                        "interval '1 day', decided_by_id = :u where id = :i"
                    ),
                    {
                        "s": status,
                        "u": None if status == "expired" else self.approver,
                        "i": request_id,
                    },
                )
        return uuid.UUID(str(request_id))


@pytest.fixture
def grants(seeded: Any, engine: Engine) -> Grants:  # noqa: ANN401
    return Grants(seeded, engine)


async def verify(
    engine: Engine,
    grants: Grants,
    request_id: object,
    *,
    tool: str = "mail.send",
    digest: str = "d" * 64,
    org: uuid.UUID | None = None,
    execution: uuid.UUID | None = None,
) -> bool:
    return await PostgresApprovalVerifier(engine).verify(
        org or grants.org,
        ApprovalGrant(token=str(request_id)),
        tool,
        digest,
        execution or grants.execution,
    )


async def test_an_approved_unexpired_grant_for_this_exact_call_verifies_once(
    engine: Engine, grants: Grants
) -> None:
    request_id = grants.make()

    first = await verify(engine, grants, request_id)
    second = await verify(engine, grants, request_id)

    assert (first, second) == (True, False)  # single use
    assert approval_row(engine, request_id)["consumed_at"] is not None


async def test_an_expired_grant_never_verifies(engine: Engine, grants: Grants) -> None:
    request_id = grants.make(expires_seconds=-60)

    assert await verify(engine, grants, request_id) is False
    assert approval_row(engine, request_id)["consumed_at"] is None


@pytest.mark.parametrize("status", ["pending", "rejected", "expired"])
async def test_a_grant_that_was_not_approved_never_verifies(
    engine: Engine, grants: Grants, status: str
) -> None:
    request_id = grants.make(status=status)

    assert await verify(engine, grants, request_id) is False


async def test_a_grant_is_bound_to_its_execution_tool_arguments_and_organization(
    engine: Engine, grants: Grants
) -> None:
    request_id = grants.make()

    assert await verify(engine, grants, request_id, tool="mail.delete") is False
    assert await verify(engine, grants, request_id, digest="e" * 64) is False
    assert await verify(engine, grants, request_id, execution=uuid.uuid4()) is False
    assert await verify(engine, grants, request_id, org=uuid.uuid4()) is False
    assert await verify(engine, grants, "not-a-uuid") is False
    assert await verify(engine, grants, request_id) is True  # none of the above used it up


def test_the_stored_request_holds_the_complete_arguments_with_digest_and_size(
    seeded: Any,  # noqa: ANN401
    store: PostgresExecutionStore,
    engine: Engine,
) -> None:
    request = seeded.execution(linear(node("n", "action.transform", {"expression": "1"})))
    body = "a long message line\n" * 500  # 10 000 characters
    arguments = {
        "method": "POST",
        "url": "https://api.example.com/x",
        "headers": {"X-Auth": "super-secret", "Content-Type": "text/plain"},
        "body": body,
    }
    view = approval_arguments("http.request", arguments)

    ticket = store.create_approval_request(
        request.organization_id,
        request.execution_id,
        "n",
        ApprovalNeeded(
            kind="tool_call",
            tool="http.request",
            arguments=view.shown,
            arguments_digest=view.digest,
            arguments_size_bytes=view.size_bytes,
        ),
        900,
    )

    action = approval_row(engine, ticket.request_id)["requested_action"]
    assert action["arguments"]["body"] == body  # not truncated, not dropped
    assert action["arguments"]["headers"] == {"X-Auth": "[REDACTED]", "Content-Type": "text/plain"}
    assert action["arguments_digest"] == view.digest
    assert action["arguments_size_bytes"] == view.size_bytes
