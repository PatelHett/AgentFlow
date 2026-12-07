"""For-Each in the chat builder (ADR-034 amendment): the model may propose a ``control.for_each``
with a body; the body is assembled and checked by the same code as the top level (mocked model)."""

import json
from typing import Any

import pytest

from agentflow_llm import MockProvider
from workflow_generator import InvalidModelOutputError, WorkflowGenerator
from workflow_generator.prompt import system_prompt
from workflow_validation import ToolInfo, ValidationContext

TEXT = ToolInfo(
    name="text.transform",
    description="Transform text.",
    input_schema={
        "type": "object",
        "additionalProperties": False,
        "properties": {"text": {"type": "string"}, "operation": {"type": "string"}},
        "required": ["text", "operation"],
    },
)
MAILBOX = ToolInfo(
    name="mailbox.read",
    description="Read the newest messages.",
    input_schema={"type": "object", "additionalProperties": False, "properties": {}},
    connection_providers=("gmail", "mock"),
)


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


def node(node_id: str, type_: str, config: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": node_id,
        "type": type_,
        "label": node_id.title(),
        "explanation": "Does the step.",
        "config": config,
    }


def loop(body_nodes: list[dict[str, Any]], body_edges: list[tuple[str, str]], **extra: Any) -> Any:
    return node(
        "each_item",
        "control.for_each",
        {
            "items": "{{ payload.items }}",
            "body": {
                "nodes": body_nodes,
                "edges": [{"source": s, "target": t} for s, t in body_edges],
            },
            **extra,
        },
    )


def answer(nodes: list[dict[str, Any]], edges: list[tuple[str, str]]) -> str:
    return json.dumps({"nodes": nodes, "edges": [{"source": s, "target": t} for s, t in edges]})


def generator(text: str) -> WorkflowGenerator:
    provider = MockProvider()
    provider.enqueue(text)
    return WorkflowGenerator(provider, ValidationContext(tools=(TEXT, MAILBOX)))


BODY = [
    node(
        "shout",
        "action.tool",
        {"tool": "text.transform", "arguments": {"text": "{{ item.title }}", "operation": "upper"}},
    ),
    node("tidy", "action.transform", {"expression": "nodes.shout.output.payload"}),
]


@pytest.mark.anyio
async def test_a_for_each_with_a_body_becomes_a_canonical_valid_graph() -> None:
    gen = generator(
        answer(
            [
                node("start", "trigger.manual", {}),
                loop(BODY, [("shout", "tidy")]),
                node("result", "output", {}),
            ],
            [("start", "each_item"), ("each_item", "result")],
        )
    )

    proposal = await gen.generate("For each item, shout its title")

    assert proposal.validation.valid, proposal.validation.issues
    [for_each] = [n for n in proposal.graph["nodes"] if n["type"] == "control.for_each"]
    assert for_each["category"] == "control"
    config = for_each["config"]
    assert config["items"] == "{{ payload.items }}"
    assert config["max_items"] == 20 and config["concurrency"] == 1
    body = config["body"]
    assert [n["id"] for n in body["nodes"]] == ["shout", "tidy"]
    shout = body["nodes"][0]
    assert shout["category"] == "action"
    assert shout["outputs"]  # ports come from the canonical contract, not the model
    assert shout["execution"]["max_attempts"] == 1
    assert shout["config"]["arguments"]["text"] == "{{ item.title }}"
    assert [(e["source"], e["target"]) for e in body["edges"]] == [("shout", "tidy")]
    assert all(e["id"] for e in body["edges"])
    assert {e.node_id for e in proposal.explanations} >= {"each_item", "shout", "tidy"}


@pytest.mark.anyio
async def test_item_outside_a_body_is_reported_by_validation() -> None:
    gen = generator(
        answer(
            [
                node("start", "trigger.manual", {}),
                node(
                    "bad",
                    "action.tool",
                    {
                        "tool": "text.transform",
                        "arguments": {"text": "{{ item.title }}", "operation": "upper"},
                    },
                ),
            ],
            [("start", "bad")],
        )
    )

    proposal = await gen.generate("Use item outside a loop")

    assert not proposal.validation.valid


@pytest.mark.anyio
@pytest.mark.parametrize(
    "inner",
    [
        node("again", "trigger.manual", {}),
        node("done", "output", {}),
        node("legacy", "agent.llm", {"prompt": "x"}),
        loop([node("t", "action.transform", {"expression": "item"})], []),  # nested loop
    ],
)
async def test_triggers_outputs_legacy_agents_and_nested_loops_stay_out_of_a_body(
    inner: dict[str, Any],
) -> None:
    gen = generator(answer([node("start", "trigger.manual", {}), loop([inner], [])], []))

    with pytest.raises(InvalidModelOutputError):
        await gen.generate("Loop")


@pytest.mark.anyio
async def test_body_nodes_pass_the_same_tool_checks_as_top_level_nodes() -> None:
    ungranted = node("shell", "action.tool", {"tool": "shell.exec", "arguments": {}})
    gen = generator(answer([node("start", "trigger.manual", {}), loop([ungranted], [])], []))

    with pytest.raises(InvalidModelOutputError) as caught:
        await gen.generate("Loop")
    assert "shell" in str(caught.value)  # the node id, never model text


@pytest.mark.anyio
@pytest.mark.parametrize(
    "config",
    [
        {"items": "{{ payload.items }}", "body": {"nodes": [], "edges": []}},  # empty body
        {"items": "{{ payload.items }}"},  # no body
        {"items": "{{ payload.items }}", "body": {"nodes": [], "edges": []}, "run": "rm -rf"},
        {"items": "{{ payload.items }}", "max_items": 1000, "body": {"nodes": [], "edges": []}},
    ],
)
async def test_malformed_for_each_settings_are_rejected(config: dict[str, Any]) -> None:
    gen = generator(
        answer([node("start", "trigger.manual", {}), node("loop", "control.for_each", config)], [])
    )

    with pytest.raises(InvalidModelOutputError):
        await gen.generate("Loop")


@pytest.mark.anyio
async def test_body_ids_must_not_clash_with_top_level_ids() -> None:
    clash = node("start", "action.transform", {"expression": "item"})
    gen = generator(answer([node("start", "trigger.manual", {}), loop([clash], [])], []))

    with pytest.raises(InvalidModelOutputError):
        await gen.generate("Loop")


@pytest.mark.anyio
async def test_a_tool_in_a_body_that_needs_a_connection_is_warned_about() -> None:
    read = node("read", "action.tool", {"tool": "mailbox.read", "arguments": {}})
    gen = generator(
        answer([node("start", "trigger.manual", {}), loop([read], [])], [("start", "each_item")])
    )

    proposal = await gen.generate("For each, read mail")

    assert any("'read'" in w.message for w in proposal.warnings)


@pytest.mark.anyio
async def test_body_and_top_level_nodes_together_stay_under_the_node_limit() -> None:
    body = [node(f"b{i}", "action.transform", {"expression": "item"}) for i in range(20)]
    top = [node(f"t{i}", "action.transform", {"expression": "payload"}) for i in range(10)]
    gen = generator(
        answer(
            [node("start", "trigger.manual", {}), *top, loop(body, [])],
            [],
        )
    )

    with pytest.raises(InvalidModelOutputError):
        await gen.generate("Too big")


def test_the_prompt_explains_for_each_bodies_and_item() -> None:
    prompt = system_prompt()

    assert "control.for_each" in prompt
    assert "{{ item" in prompt
    assert "body" in prompt
