"""ADR-019 at run time: References, the shared expression roots, the `output` node and `agent.run`.

Real Temporal time-skipping environment, in-memory store, real tool runner with in-memory ports.
"""

from collections.abc import AsyncIterator
from typing import Any

import pytest
from execution_support import (
    ORG,
    Harness,
    InMemoryExecutionStore,
    edge,
    graph,
    node,
    running_worker,
    trigger,
)
from pydantic import BaseModel, ConfigDict
from temporalio.client import WorkflowFailureError
from temporalio.contrib.pydantic import pydantic_data_converter
from temporalio.testing import WorkflowEnvironment

from agentflow_execution import ErrorType, ExecutionStatus
from agentflow_llm import MockProvider
from agentflow_tools import (
    InMemoryAuditSink,
    InMemoryIdempotencyStore,
    InMemoryToolPermissions,
    ToolRegistry,
    ToolRunner,
    default_tool_registry,
)
from agentflow_tools.spec import ToolContext, ToolSpec
from worker.registry import (
    AgentRunRequest,
    AgentRunResult,
    AgentVersionUnavailableError,
    default_registry,
    make_agent_run_handler,
)
from worker.store import StepStatus

pytestmark = pytest.mark.anyio


class ShoutInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    text: str


class ShoutOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    text: str


async def _shout(context: ToolContext, data: Any) -> BaseModel:  # noqa: ANN401
    assert isinstance(data, ShoutInput)
    return ShoutOutput(text=data.text.upper() + "!")


def shout_tool() -> ToolSpec:
    """A tool the platform has never heard of: registering it is all it takes (no schema change)."""
    return ToolSpec(
        name="demo.shout",
        description="Shout text",
        input_model=ShoutInput,
        output_model=ShoutOutput,
        handler=_shout,
    )


def _runner() -> ToolRunner:
    registry = ToolRegistry()
    for spec in default_tool_registry().names():
        registry.register(default_tool_registry().get(spec))
    registry.register(shout_tool())
    registry.seal()
    permissions = InMemoryToolPermissions({ORG: {"text.transform", "json.extract", "demo.shout"}})
    return ToolRunner(
        registry, permissions, InMemoryAuditSink(), idempotency=InMemoryIdempotencyStore()
    )


class FakeAgents:
    """Stands in for ADR-020's Agent Version store and runner: immutable versions by id, and a
    live Agent that can be archived. ``run`` may only be addressed by version id."""

    def __init__(self) -> None:
        self.versions = {"av-1": "summarize in one line"}
        self.live_agent_prompt = "LIVE DRAFT PROMPT"
        self.archived = False
        self.runs: list[AgentRunRequest] = []

    async def run(self, request: AgentRunRequest) -> AgentRunResult:
        self.runs.append(request)
        if request.agent_version_id not in self.versions:
            raise AgentVersionUnavailableError(request.agent_version_id)
        prompt = self.versions[request.agent_version_id]
        return AgentRunResult(output={"summary": f"[{prompt}] {request.inputs.get('text')}"})


@pytest.fixture
async def agents() -> FakeAgents:
    return FakeAgents()


@pytest.fixture
async def harness(agents: FakeAgents) -> AsyncIterator[Harness]:
    store = InMemoryExecutionStore()
    runner = _runner()
    registry = default_registry(lambda: MockProvider(), tools=runner)
    registry.register("agent.run", make_agent_run_handler(agents))
    async with (
        await WorkflowEnvironment.start_time_skipping(
            data_converter=pydantic_data_converter
        ) as env,
        running_worker(env.client, store, registry, tools=runner) as h,
    ):
        yield h


def tool(node_id: str, name: str, arguments: dict[str, Any], **kwargs: Any) -> dict[str, Any]:  # noqa: ANN401
    return node(node_id, "action.tool", {"tool": name, "arguments": arguments}, **kwargs)


def chain(*middle: dict[str, Any]) -> dict[str, Any]:
    nodes = [trigger(), *middle]
    return graph(nodes, [edge(a["id"], b["id"]) for a, b in zip(nodes, nodes[1:], strict=False)])


async def failed(harness: Harness, definition: dict[str, Any], **kwargs: Any) -> dict[str, Any]:  # noqa: ANN401
    request = harness.request(definition, **kwargs)
    with pytest.raises(WorkflowFailureError):
        await (await harness.start(request)).result()
    assert harness.store.statuses[request.execution_id] is ExecutionStatus.FAILED
    return harness.store.errors[request.execution_id] or {}


async def test_a_new_tool_runs_in_an_action_tool_node_without_any_schema_change(
    harness: Harness,
) -> None:
    definition = chain(tool("loud", "demo.shout", {"text": "{{ payload.name }}"}))

    _, result = await harness.run(definition, trigger_input={"name": "ada"})

    assert result.status == ExecutionStatus.COMPLETED
    assert result.output == {"loud": {"text": "ADA!"}}


async def test_payload_alias_and_node_references_resolve_whole_and_interpolated_values(
    harness: Harness,
) -> None:
    definition = chain(
        tool("first", "demo.shout", {"text": "{{ payload.name }}"}),
        tool(
            "second", "demo.shout", {"text": "{{ nodes.first.output.text }} / {{ payload.name }}"}
        ),
    )

    _, result = await harness.run(definition, trigger_input={"name": "ada"})

    assert result.output == {"second": {"text": "ADA! / ADA!"}}


async def test_a_whole_value_reference_keeps_its_type(harness: Harness) -> None:
    definition = chain(
        tool("pick", "json.extract", {"data": "{{ payload.doc }}", "path": "a.b[1]"}),
    )

    _, result = await harness.run(definition, trigger_input={"doc": {"a": {"b": [1, 2, 3]}}})

    assert result.output == {"pick": {"found": True, "value": 2}}


async def test_a_reference_reaches_a_non_adjacent_upstream_node(harness: Harness) -> None:
    definition = chain(
        tool("first", "demo.shout", {"text": "a"}),
        node("pass", "action.transform", {"expression": "{'other': 1}"}),
        tool("last", "demo.shout", {"text": "{{ nodes.first.output.text }}"}),
    )

    _, result = await harness.run(definition)

    assert result.output == {"last": {"text": "A!!"}}


@pytest.mark.parametrize(
    "reference",
    [
        "{{ payload.missing }}",  # absent key
        "{{ payload.items[5] }}",  # list index out of range
        "{{ payload.nothing }}",  # present but null
        "{{ payload.name.deeper }}",  # descends into a string
        "{{ nodes.start.output.missing }}",
    ],
)
async def test_a_missing_path_fails_the_step_and_never_resolves_to_null(
    harness: Harness, reference: str
) -> None:
    definition = chain(
        tool("loud", "demo.shout", {"text": reference}, max_attempts=3),
    )

    error = await failed(
        harness, definition, trigger_input={"name": "ada", "items": [1], "nothing": None}
    )

    assert error["type"] == "ReferenceUnresolved"
    assert harness.store.attempts(next(iter(harness.store.statuses)), "loud") == 1  # not retried


async def test_an_unresolved_reference_message_names_the_reference_not_a_value(
    harness: Harness,
) -> None:
    secret = "do-not-leak-me"
    definition = chain(tool("loud", "demo.shout", {"text": "{{ payload.secret.gone }}"}))

    error = await failed(harness, definition, trigger_input={"secret": secret})

    assert "payload.secret.gone" in error["message"]
    assert secret not in error["message"]


async def test_a_resolved_value_over_the_cap_fails_with_reference_value_too_large(
    harness: Harness,
) -> None:
    definition = chain(tool("loud", "demo.shout", {"text": "{{ payload.big }}"}))

    error = await failed(harness, definition, trigger_input={"big": "x" * (256 * 1024 + 1)})

    assert error["type"] == "ReferenceValueTooLarge"


async def test_a_value_of_the_wrong_type_for_a_declared_port_fails_with_reference_type_error(
    harness: Harness,
) -> None:
    producer = node("make", "action.transform", {"expression": "{'doc': 'not an object'}"})
    producer["outputs"] = [{"name": "doc", "type": "object", "required": True}]
    definition = chain(
        producer, tool("pick", "json.extract", {"data": "{{ nodes.make.output.doc }}"})
    )

    error = await failed(harness, definition)

    assert error["type"] == "ReferenceTypeError"


async def test_expressions_gain_payload_and_nodes_and_keep_the_old_names(harness: Harness) -> None:
    definition = chain(
        node("a", "action.transform", {"expression": "{'v': payload.n + 1}"}),
        node(
            "b",
            "action.transform",
            {"expression": "{'new': nodes.a.output.v + payload.n, 'old': input.n + v}"},
        ),
    )

    _, result = await harness.run(definition, trigger_input={"n": 10})

    assert result.output == {"b": {"new": 21, "old": 21}}


async def test_an_output_node_defines_the_execution_result(harness: Harness) -> None:
    definition = graph(
        [
            trigger(),
            node("a", "action.transform", {"expression": "{'v': 1}"}),
            node("b", "action.transform", {"expression": "{'w': 2}"}),
            node("out", "output"),
        ],
        [edge("start", "a"), edge("start", "b"), edge("a", "out")],
    )

    _, result = await harness.run(definition)

    assert result.output == {"v": 1}  # exactly the output node's input; `b` is not in the result


async def test_a_workflow_without_an_output_node_keeps_the_adr_011_result_rule(
    harness: Harness,
) -> None:
    definition = chain(node("a", "action.transform", {"expression": "{'v': 1}"}))

    _, result = await harness.run(definition)

    assert result.output == {"a": {"v": 1}}


async def test_agent_run_runs_the_saved_agent_version_not_the_live_agent(
    harness: Harness, agents: FakeAgents
) -> None:
    definition = chain(
        node(
            "ask",
            "agent.run",
            {"agent_version_id": "av-1", "inputs": {"text": "{{ payload.body }}", "n": 2}},
        ),
    )
    agents.live_agent_prompt = "EDITED AFTER THE WORKFLOW WAS SAVED"
    agents.archived = True  # archiving the Agent must not break a saved Workflow Version

    _, result = await harness.run(definition, trigger_input={"body": "hello"})

    assert result.output == {"ask": {"summary": "[summarize in one line] hello"}}
    assert [r.agent_version_id for r in agents.runs] == ["av-1"]
    assert agents.runs[0].inputs == {"text": "hello", "n": 2}


async def test_agent_run_with_an_unavailable_version_fails_before_any_model_call(
    harness: Harness, agents: FakeAgents
) -> None:
    del agents.versions["av-1"]
    definition = chain(node("ask", "agent.run", {"agent_version_id": "av-1", "inputs": {}}))

    error = await failed(harness, definition)

    assert error["type"] == "AgentVersionUnavailable"


async def test_agent_llm_still_runs_and_does_not_block_on_its_deprecation_warning() -> None:
    provider = MockProvider()
    provider.enqueue('{"action": "final", "output": {"answer": "42"}}')
    store = InMemoryExecutionStore()
    async with (
        await WorkflowEnvironment.start_time_skipping(
            data_converter=pydantic_data_converter
        ) as env,
        running_worker(env.client, store, default_registry(lambda: provider)) as h,
    ):
        definition = chain(node("llm", "agent.llm", {"prompt": "answer"}))
        _, result = await h.run(definition)

    assert result.status == ExecutionStatus.COMPLETED
    assert result.output == {"llm": {"answer": "42"}}
    assert StepStatus.COMPLETED in store.step_statuses(next(iter(store.statuses))).values()


def test_error_type_names_are_the_published_ones() -> None:
    assert ErrorType.REFERENCE_UNRESOLVED.value == "ReferenceUnresolved"
    assert ErrorType.REFERENCE_TYPE_ERROR.value == "ReferenceTypeError"
    assert ErrorType.REFERENCE_VALUE_TOO_LARGE.value == "ReferenceValueTooLarge"
    assert ErrorType.AGENT_VERSION_UNAVAILABLE.value == "AgentVersionUnavailable"
