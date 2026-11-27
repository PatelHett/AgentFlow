"""ADR-012 end to end with fakes: manual trigger -> email search (5 newest unread) -> summarize.

Real Temporal time-skipping environment, in-memory store, mock mail connector, mock LLM.
"""

import datetime as dt
import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass

import pytest
from execution_support import (
    ORG,
    OWNER,
    Harness,
    InMemoryExecutionStore,
    edge,
    graph,
    node,
    running_worker,
    trigger,
)
from temporalio.client import WorkflowFailureError
from temporalio.contrib.pydantic import pydantic_data_converter
from temporalio.testing import WorkflowEnvironment

from agentflow_execution import ExecutionStatus
from agentflow_integrations import MockMailConnector, TokenSet
from agentflow_llm import MockProvider
from agentflow_tools import (
    BuiltinDependencies,
    InMemoryAuditSink,
    InMemoryConnectionResolver,
    InMemoryIdempotencyStore,
    InMemoryToolPermissions,
    ToolRunner,
    default_tool_registry,
)
from worker.registry import default_registry
from worker.store import StepStatus
from workflow_validation import IntegrationConnection

pytestmark = pytest.mark.anyio

MAIL_CONNECTION = IntegrationConnection(id="mail-1", provider="mock")


@dataclass
class Rig:
    harness: Harness
    mail: MockMailConnector
    llm: MockProvider
    audit: InMemoryAuditSink
    permissions: InMemoryToolPermissions


@pytest.fixture
async def rig() -> AsyncIterator[Rig]:
    mail = MockMailConnector(newest_first=True)
    llm = MockProvider()
    audit = InMemoryAuditSink()
    permissions = InMemoryToolPermissions(
        {ORG: {"email.search", "email.summarize", "text.transform"}}
    )
    resolver = InMemoryConnectionResolver(default_acting_user=OWNER)
    resolver.add(
        ORG,
        "mail-1",
        mail,
        TokenSet("secret-access-token", "secret-refresh", dt.datetime(2099, 1, 1, tzinfo=dt.UTC)),
        owner_user_id=OWNER,
    )
    runner = ToolRunner(
        default_tool_registry(BuiltinDependencies(llm_provider=lambda: llm)),
        permissions,
        audit,
        idempotency=InMemoryIdempotencyStore(),
        connections=resolver,
    )
    store = InMemoryExecutionStore()
    async with (
        await WorkflowEnvironment.start_time_skipping(
            data_converter=pydantic_data_converter
        ) as env,
        running_worker(
            env.client, store, default_registry(lambda: llm, tools=runner), tools=runner
        ) as h,
    ):
        yield Rig(h, mail, llm, audit, permissions)


def _summary_workflow(limit: int = 5) -> dict[str, object]:
    search = node(
        "search",
        "action.tool",
        {"tool": "email.search", "arguments": {"limit": limit}, "connection_id": "mail-1"},
    )
    summarize = node(
        "summarize",
        "action.tool",
        {"tool": "email.summarize", "arguments": {"messages": {"expr": "messages"}}},
        timeout_seconds=60,
    )
    return graph(
        [trigger(), search, summarize], [edge("start", "search"), edge("search", "summarize")]
    )


async def test_the_target_use_case_summarizes_the_five_newest_unread_emails(rig: Rig) -> None:
    for n in range(1, 9):
        rig.mail.add_message(f"m{n}", text=f"body of mail {n}", subject=f"Subject {n}")
    for n in range(1, 6):
        rig.llm.enqueue(f'{{"summary": "summary {n}"}}')

    request, result = await rig.harness.run(_summary_workflow(), connections=(MAIL_CONNECTION,))

    assert result.status == ExecutionStatus.COMPLETED
    assert result.output is not None
    summaries = result.output["summarize"]["summaries"]
    assert [s["message_id"] for s in summaries] == ["m8", "m7", "m6", "m5", "m4"]
    assert [s["summary"] for s in summaries] == [f"summary {n}" for n in range(1, 6)]
    store = rig.harness.store
    assert store.step_statuses(request.execution_id) == {
        "start": StepStatus.COMPLETED,
        "search": StepStatus.COMPLETED,
        "summarize": StepStatus.COMPLETED,
    }
    # untrusted mail reached the model only as delimited data; no credential did
    prompts = " ".join(m.content for r in rig.llm.requests for m in r.messages)
    assert "secret-access-token" not in prompts
    assert "body of mail 8" in prompts


async def test_every_tool_call_of_the_execution_is_in_the_audit_trail(rig: Rig) -> None:
    rig.mail.add_message("m1", text="hello")
    rig.llm.enqueue('{"summary": "hi"}')

    request, result = await rig.harness.run(_summary_workflow(1), connections=(MAIL_CONNECTION,))

    assert result.status == ExecutionStatus.COMPLETED
    entries = [(e.tool, e.outcome, e.node_id, e.execution_id) for e in rig.audit.entries]
    assert entries == [
        ("email.search", "succeeded", "search", request.execution_id),
        ("email.summarize", "succeeded", "summarize", request.execution_id),
    ]


async def test_a_workflow_using_a_tool_the_organization_has_not_enabled_never_runs(
    rig: Rig,
) -> None:
    rig.permissions.revoke(ORG, "email.summarize")
    rig.mail.add_message("m1", text="hello")
    request = rig.harness.request(_summary_workflow(1), connections=(MAIL_CONNECTION,))

    with pytest.raises(WorkflowFailureError):
        await (await rig.harness.start(request)).result()

    store = rig.harness.store
    assert store.statuses[request.execution_id] is ExecutionStatus.FAILED
    assert (store.errors[request.execution_id] or {})["type"] == "WorkflowInvalid"
    assert "MISSING_PERMISSION" in (store.errors[request.execution_id] or {})["message"]
    assert rig.audit.entries == []  # nothing was invoked


async def test_a_connection_of_another_organization_cannot_be_used_by_a_node(rig: Rig) -> None:
    rig.mail.add_message("m1", text="hello")
    other_org = uuid.UUID("00000000-0000-0000-0000-0000000000b2")
    # the version validates (the context lists mail-1) but the resolver knows it only for ORG
    rig.permissions.grant(other_org, "email.search")
    rig.permissions.grant(other_org, "email.summarize")
    request = rig.harness.request(_summary_workflow(1), connections=(MAIL_CONNECTION,))
    request = request.model_copy(update={"organization_id": other_org})

    with pytest.raises(WorkflowFailureError):
        await (await rig.harness.start(request)).result()

    assert rig.harness.store.statuses[request.execution_id] is ExecutionStatus.FAILED
    assert [e.outcome for e in rig.audit.entries] == ["denied"]
    assert rig.audit.entries[0].organization_id == other_org
