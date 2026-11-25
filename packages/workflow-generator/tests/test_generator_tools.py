"""ADR-012 glue: the generator offers `action.tool` but only for tools registered for the org."""

import json
from typing import Any

import pytest

from agentflow_llm import MockProvider
from workflow_generator import InvalidModelOutputError, WorkflowGenerator
from workflow_validation import ToolInfo, ValidationContext

TOOLS = (
    ToolInfo(
        name="text.transform",
        description="Transform text.",
        input_schema={
            "type": "object",
            "properties": {"text": {"type": "string"}, "operation": {"type": "string"}},
            "required": ["text", "operation"],
        },
    ),
    ToolInfo(
        name="json.extract",
        description="Extract JSON.",
        input_schema={"type": "object"},
        granted=False,
    ),
)


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


def _node(node_id: str, type_: str, config: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": node_id,
        "type": type_,
        "label": node_id,
        "explanation": "Does it.",
        "config": config,
    }


def _reply(tool: str) -> str:
    return json.dumps(
        {
            "nodes": [
                _node("start", "trigger.manual", {}),
                _node(
                    "shout",
                    "action.tool",
                    {"tool": tool, "arguments": {"text": "hi", "operation": "uppercase"}},
                ),
            ],
            "edges": [{"source": "start", "target": "shout"}],
        }
    )


def _generator(provider: MockProvider, tools: tuple[ToolInfo, ...] = TOOLS) -> WorkflowGenerator:
    return WorkflowGenerator(provider, ValidationContext(tools=tools))


@pytest.mark.anyio
async def test_a_registered_granted_tool_can_be_proposed() -> None:
    provider = MockProvider()
    provider.enqueue(_reply("text.transform"))

    proposal = await _generator(provider).generate("Shout hi")

    assert proposal.validation.valid, proposal.validation.issues
    assert [n["type"] for n in proposal.graph["nodes"]] == ["trigger.manual", "action.tool"]


@pytest.mark.anyio
@pytest.mark.parametrize("tool", ["shell.exec", "json.extract"])
async def test_unregistered_or_ungranted_tools_are_rejected(tool: str) -> None:
    provider = MockProvider()
    provider.enqueue(_reply(tool))

    with pytest.raises(InvalidModelOutputError):
        await _generator(provider).generate("Do something")


@pytest.mark.anyio
async def test_without_any_tools_the_generator_cannot_propose_tool_nodes() -> None:
    provider = MockProvider()
    provider.enqueue(_reply("text.transform"))

    with pytest.raises(InvalidModelOutputError):
        await _generator(provider, tools=()).generate("Shout hi")


@pytest.mark.anyio
async def test_the_prompt_lists_only_the_registered_granted_tools() -> None:
    provider = MockProvider()
    provider.enqueue(_reply("text.transform"))

    await _generator(provider).generate("Shout hi")

    system = provider.requests[0].messages[0].content
    assert "action.tool" in system
    assert "text.transform" in system
    assert "json.extract" not in system  # registered but not enabled for the organization


@pytest.mark.anyio
async def test_the_model_cannot_choose_a_connection_for_a_tool() -> None:
    provider = MockProvider()
    provider.enqueue(
        json.dumps(
            {
                "nodes": [
                    _node("start", "trigger.manual", {}),
                    _node(
                        "shout",
                        "action.tool",
                        {"tool": "text.transform", "arguments": {}, "connection_id": "c1"},
                    ),
                ],
                "edges": [],
            }
        )
    )

    with pytest.raises(InvalidModelOutputError):
        await _generator(provider).generate("Shout hi")
