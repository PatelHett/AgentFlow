"""ADR-019 seam: References in `action.tool.arguments` / `agent.run.inputs` through validate()."""

from typing import Any

import pytest

from workflow_validation import ToolInfo, ValidationContext, validate

TOOL = ToolInfo(
    name="demo.echo",
    input_schema={
        "type": "object",
        "properties": {"text": {"type": "string"}, "limit": {"type": "integer"}},
        "additionalProperties": False,
    },
)
CTX = ValidationContext(tools=(TOOL,))


def node(node_id: str, type_: str, config: dict[str, Any] | None = None) -> dict[str, Any]:
    category = type_.split(".")[0]
    return {
        "id": node_id,
        "type": type_,
        "category": category,
        "config": config or {},
        "inputs": [] if type_.startswith("trigger.") else [port("payload", "any")],
        "outputs": [port("payload", "any")],
        "metadata": {"label": node_id, "description": None, "position": {"x": 0, "y": 0}},
        "execution": {"timeout_seconds": None, "max_attempts": 1, "retry_backoff_seconds": 0},
    }


def graph(nodes: list[dict[str, Any]], *edges: tuple[str, str]) -> dict[str, Any]:
    return {
        "schema_version": "1.0",
        "nodes": nodes,
        "edges": [
            {"id": f"e{i}", "source": s, "target": t, "source_handle": None}
            for i, (s, t) in enumerate(edges)
        ],
    }


def codes(definition: dict[str, Any], context: ValidationContext) -> set[str]:
    return {i.code.value for i in validate(definition, context).issues}


def port(name: str, type_: str) -> dict[str, Any]:
    return {"name": name, "type": type_, "required": True}


def source(node_id: str = "src") -> dict[str, Any]:
    """A tool node with declared (closed) output ports `messages: array` and `count: integer`."""
    n = node(node_id, "action.tool", {"tool": "demo.echo", "arguments": {}})
    return {**n, "outputs": [port("messages", "array"), port("count", "integer")]}


def consumer(arguments: dict[str, Any], node_id: str = "dst") -> dict[str, Any]:
    return node(node_id, "action.tool", {"tool": "demo.echo", "arguments": arguments})


def flow(arguments: dict[str, Any]) -> dict[str, Any]:
    return graph(
        [node("t", "trigger.manual"), source(), consumer(arguments)], ("t", "src"), ("src", "dst")
    )


def found(arguments: dict[str, Any]) -> set[str]:
    return codes(flow(arguments), CTX)


def test_valid_references_are_accepted() -> None:
    arguments = {
        "text": "got {{ nodes.src.output.messages[0].subject }} and {{ payload.name }}",
        "limit": "{{ nodes.src.output.count }}",
    }
    report = validate(flow(arguments), CTX)
    assert report.valid, report.issues


def test_reference_to_an_unknown_node_is_rejected() -> None:
    assert "REFERENCE_UNKNOWN_NODE" in found({"text": "{{ nodes.ghost.output.messages }}"})


def test_reference_to_an_undeclared_port_is_rejected() -> None:
    assert "REFERENCE_UNKNOWN_PORT" in found({"text": "{{ nodes.src.output.nope }}"})


def test_reference_to_a_forward_node_is_rejected() -> None:
    definition = graph(
        [
            node("t", "trigger.manual"),
            consumer({"text": "{{ nodes.later.output.x }}"}, "dst"),
            consumer({}, "later"),
        ],
        ("t", "dst"),
        ("dst", "later"),
    )
    assert "REFERENCE_FORWARD" in codes(definition, CTX)


def test_reference_to_a_node_on_an_unchosen_branch_path_is_rejected() -> None:
    branch = node("b", "condition.branch", {"expression": "true"})
    left = {**source("left")}
    definition = graph(
        [
            node("t", "trigger.manual"),
            branch,
            left,
            consumer({"text": "{{ nodes.left.output.messages }}"}, "dst"),
        ],
        ("t", "b"),
        ("b", "left"),
        ("b", "dst"),
        ("left", "dst"),
    )
    assert "REFERENCE_FORWARD" in codes(definition, CTX)


def test_reference_to_a_node_that_always_executes_is_accepted() -> None:
    branch = node("b", "condition.branch", {"expression": "true"})
    definition = graph(
        [
            node("t", "trigger.manual"),
            source(),
            branch,
            consumer({"limit": "{{ nodes.src.output.count }}"}, "dst"),
        ],
        ("t", "src"),
        ("src", "b"),
        ("b", "dst"),
    )
    assert validate(definition, CTX).valid


@pytest.mark.parametrize("root", ["secrets", "os", "env", "input"])
def test_unknown_root_is_rejected(root: str) -> None:
    assert "UNKNOWN_REFERENCE_ROOT" in found({"text": "{{ " + root + ".x }}"})


@pytest.mark.parametrize(
    "inner",
    [
        "nodes.src.output.count + 1",
        "len(nodes.src.output.messages)",
        "nodes.src.output.messages | upper",
        "nodes.src.output.messages[nodes.src.output.count]",
        "nodes.src.output.messages[-1]",
        "__import__('os')",
        "payload.a if payload.b else payload.c",
        "",
    ],
)
def test_operators_calls_and_filters_are_not_pure(inner: str) -> None:
    assert "REFERENCE_NOT_PURE" in found({"text": "{{ " + inner + " }}"})


def test_unterminated_reference_is_not_pure() -> None:
    assert "REFERENCE_NOT_PURE" in found({"text": "{{ payload.x"})


def test_paths_deeper_than_eight_segments_are_rejected() -> None:
    deep = "payload" + ".a" * 9
    shallow = "payload" + ".a" * 8
    assert "REFERENCE_TOO_DEEP" in found({"text": "{{ " + deep + " }}"})
    assert "REFERENCE_TOO_DEEP" not in found({"text": "{{ " + shallow + " }}"})


def test_reference_count_and_length_are_limited() -> None:
    many = " ".join("{{ payload.a }}" for _ in range(21))
    assert "REFERENCE_LIMIT_EXCEEDED" in found({"text": many})
    assert "REFERENCE_LIMIT_EXCEEDED" in found({"text": "{{ payload." + "a" * 260 + " }}"})


def test_whole_value_reference_must_match_the_argument_type() -> None:
    assert "REFERENCE_TYPE_MISMATCH" in found({"limit": "{{ nodes.src.output.messages }}"})
    assert "REFERENCE_TYPE_MISMATCH" not in found({"limit": "{{ nodes.src.output.count }}"})


def test_item_outside_a_for_each_body_is_rejected() -> None:
    assert "ITEM_OUTSIDE_FOR_EACH" in found({"text": "{{ item.name }}"})


def test_references_are_checked_in_agent_run_inputs() -> None:
    agent = node(
        "a", "agent.run", {"agent_version_id": "v", "inputs": {"x": "{{ nodes.ghost.output.y }}"}}
    )
    definition = graph([node("t", "trigger.manual"), agent], ("t", "a"))
    assert "REFERENCE_UNKNOWN_NODE" in codes(definition, ValidationContext())


def test_expression_arguments_and_other_node_fields_are_not_scanned() -> None:
    arguments = {"text": {"expr": "input.name"}}
    assert validate(flow(arguments), CTX).valid
    transform = node("x", "action.transform", {"expression": "'{{ nope }}'"})
    definition = graph([node("t", "trigger.manual"), transform], ("t", "x"))
    assert validate(definition, CTX).valid


def test_nested_argument_values_are_scanned() -> None:
    assert "REFERENCE_UNKNOWN_NODE" in found({"text": {"k": ["{{ nodes.ghost.output.a }}"]}})
