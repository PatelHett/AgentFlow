"""Wave 1 end to end with fakes (ADR-019, 020, 021, 031, 032): the two target use cases and the
private-data separation rule, through the real validator, real reference resolution, Temporal's
time-skipping environment, a mock LLM, a mock mailbox connector and a mock search provider.
No network, no credentials.
"""

import datetime as dt
import json
import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Any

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
from agentflow_tools.agent_config import AgentSettings
from agentflow_tools.validation import tool_infos
from agentflow_tools.web_search import MockSearchProvider, SearchResult, WebSearchDependencies
from worker.agent_versions import InMemoryAgentVersionLoader
from worker.registry import default_registry
from worker.store import StepStatus
from workflow_validation import (
    AgentVersionInfo,
    IntegrationConnection,
    ValidationContext,
    validate,
)

pytestmark = pytest.mark.anyio

MAIL = IntegrationConnection(id="mail-1", provider="mock")
GRANTED = {"mailbox.read", "web.search", "web.fetch"}


@dataclass
class Rig:
    harness: Harness
    mail: MockMailConnector
    llm: MockProvider
    search: MockSearchProvider
    versions: InMemoryAgentVersionLoader
    audit: InMemoryAuditSink
    runner: ToolRunner

    def summarizer(self) -> uuid.UUID:
        """A published Summarizer Agent Version: no tools, one model."""
        settings = AgentSettings(
            name="Summarizer",
            system_prompt="Summarize what you are given. Answer with a `text` field.",
            provider="openai",
            model="gpt-4o-mini",
            temperature=0.1,
            allowed_tools=[],
        )
        return self.versions.add(ORG, settings.model_dump(mode="json"))


@pytest.fixture
async def rig() -> AsyncIterator[Rig]:
    mail = MockMailConnector(newest_first=True)
    llm = MockProvider()
    search = MockSearchProvider(
        [
            SearchResult(
                title=f"Hit {n}",
                url=f"https://example.test/{n}",
                snippet=f"snippet {n}",
                source_engine=["mock"],
            )
            for n in range(1, 6)
        ]
    )
    audit = InMemoryAuditSink()
    resolver = InMemoryConnectionResolver(default_acting_user=OWNER)
    resolver.add(
        ORG,
        "mail-1",
        mail,
        TokenSet("secret-access-token", "secret-refresh", dt.datetime(2099, 1, 1, tzinfo=dt.UTC)),
        owner_user_id=OWNER,
    )
    runner = ToolRunner(
        default_tool_registry(
            BuiltinDependencies(
                llm_provider=lambda: llm, web_search=WebSearchDependencies(provider=search)
            )
        ),
        InMemoryToolPermissions({ORG: set(GRANTED)}),
        audit,
        idempotency=InMemoryIdempotencyStore(),
        connections=resolver,
    )
    versions = InMemoryAgentVersionLoader()
    async with (
        await WorkflowEnvironment.start_time_skipping(
            data_converter=pydantic_data_converter
        ) as env,
        running_worker(
            env.client,
            InMemoryExecutionStore(),
            default_registry(lambda: llm, tools=runner, agent_versions=versions),
            tools=runner,
        ) as h,
    ):
        yield Rig(h, mail, llm, search, versions, audit, runner)


def agent_node(version: uuid.UUID, **inputs: str) -> dict[str, Any]:
    return node("summarize", "agent.run", {"agent_version_id": str(version), "inputs": inputs}) | {
        "outputs": [{"name": "text", "type": "string", "required": True}]
    }


def mailbox_workflow(version: uuid.UUID) -> dict[str, Any]:
    read = node(
        "read",
        "action.tool",
        {
            "tool": "mailbox.read",
            "arguments": {"limit": 5, "unread_only": True},
            "connection_id": "mail-1",
        },
    )
    agent = agent_node(version, messages="{{ nodes.read.output.messages }}")
    return graph(
        [trigger(), read, agent, node("out", "output")],
        [edge("start", "read"), edge("read", "summarize"), edge("summarize", "out")],
    )


async def test_scenario_a_manual_trigger_reads_five_unread_mails_and_a_summarizer_agent_summarizes(
    rig: Rig,
) -> None:
    for n in range(1, 9):
        rig.mail.add_message(f"u{n}", text=f"body of unread mail {n}", subject=f"Subject {n}")
    rig.mail.add_message("old", text="already read", unread=False)
    version = rig.summarizer()
    rig.llm.enqueue('{"action": "final", "output": {"text": "five mails: summarized"}}')

    request, result = await rig.harness.run(mailbox_workflow(version), connections=(MAIL,))

    assert result.status == ExecutionStatus.COMPLETED
    assert result.output == {"text": "five mails: summarized"}
    store = rig.harness.store
    read = store.steps[(request.execution_id, "read", 1)]
    assert read.status is StepStatus.COMPLETED
    assert read.output is not None and read.output["count"] == 5  # the 5 newest UNREAD
    step = store.steps[(request.execution_id, "summarize", 1)]
    assert step.status is StepStatus.COMPLETED
    details = step.details or {}
    assert details["agent_version_id"] == str(version)  # ADR-032 inspector fields
    assert details["settings_snapshot"]["model"] == "gpt-4o-mini"
    assert details["settings_snapshot"]["provider"] == "openai"
    assert details["settings_snapshot"]["temperature"] == 0.1
    assert details["tool_calls"] == []
    prompt = json.dumps([m.content for m in rig.llm.requests[0].messages])
    assert "body of unread mail 8" in prompt and "already read" not in prompt
    assert "<untrusted source=" in prompt  # mail content reaches the model labelled (ADR-031)


async def test_scenario_b_schedule_trigger_searches_the_web_and_a_summarizer_agent_summarizes(
    rig: Rig,
) -> None:
    version = rig.summarizer()
    rig.llm.enqueue('{"action": "final", "output": {"text": "news digest"}}')
    search = node(
        "search",
        "action.tool",
        {"tool": "web.search", "arguments": {"query": "agent platforms", "max_results": 5}},
    )
    definition = graph(
        [
            node("start", "trigger.schedule", {"cron": "0 8 * * *"}),
            search,
            agent_node(version, results="{{ nodes.search.output.results }}"),
            node("out", "output"),
        ],
        [edge("start", "search"), edge("search", "summarize"), edge("summarize", "out")],
    )
    request = rig.harness.request(definition)
    request = request.model_copy(update={"trigger_type": "schedule"})

    result = await (await rig.harness.start(request)).result()

    assert result.status == ExecutionStatus.COMPLETED
    assert result.output == {"text": "news digest"}
    assert [r.max_results for r in rig.search.requests] == [5]
    step = rig.harness.store.steps[(request.execution_id, "summarize", 1)]
    assert (step.details or {})["agent_version_id"] == str(version)
    prompt = json.dumps([m.content for m in rig.llm.requests[0].messages])
    assert "https://example.test/5" in prompt  # all five results reached the Agent


async def test_a_workflow_wiring_mailbox_output_into_web_search_is_rejected_by_the_validator(
    rig: Rig,
) -> None:
    definition = graph(
        [
            trigger(),
            node(
                "read",
                "action.tool",
                {"tool": "mailbox.read", "arguments": {}, "connection_id": "mail-1"},
            ),
            node(
                "leak",
                "action.tool",
                {"tool": "web.search", "arguments": {"query": "{{ nodes.read.output.messages }}"}},
            ),
        ],
        [edge("start", "read"), edge("read", "leak")],
    )
    context = ValidationContext(connections=(MAIL,), tools=tool_infos(rig.runner.registry, GRANTED))

    report = validate(definition, context)

    assert not report.valid
    assert "PRIVATE_DATA_REACHES_EGRESS" in {i.code.value for i in report.issues}


async def test_the_worker_refuses_to_run_that_workflow(rig: Rig) -> None:
    definition = graph(
        [
            trigger(),
            node(
                "read",
                "action.tool",
                {"tool": "mailbox.read", "arguments": {}, "connection_id": "mail-1"},
            ),
            node("leak", "action.tool", {"tool": "web.search", "arguments": {"query": "x"}}),
        ],
        [edge("start", "read"), edge("read", "leak")],
    )
    request = rig.harness.request(definition, connections=(MAIL,))

    with pytest.raises(WorkflowFailureError):
        await (await rig.harness.start(request)).result()

    assert rig.harness.store.statuses[request.execution_id] is ExecutionStatus.FAILED
    assert rig.search.requests == []  # nothing was sent out


async def test_an_agent_run_node_naming_an_unknown_version_is_refused_before_it_runs(
    rig: Rig,
) -> None:
    definition = graph(
        [trigger(), agent_node(uuid.uuid4()), node("out", "output")],
        [edge("start", "summarize"), edge("summarize", "out")],
    )
    context = ValidationContext(agent_versions=(AgentVersionInfo(id=str(uuid.uuid4())),))
    assert "UNKNOWN_AGENT_VERSION" in {i.code.value for i in validate(definition, context).issues}

    request = rig.harness.request(definition)
    with pytest.raises(WorkflowFailureError):
        await (await rig.harness.start(request)).result()

    assert rig.harness.store.statuses[request.execution_id] is ExecutionStatus.FAILED
    error = rig.harness.store.errors[request.execution_id] or {}
    assert "UNKNOWN_AGENT_VERSION" in error["message"]  # the worker's plan validation found it
    assert rig.llm.requests == []
