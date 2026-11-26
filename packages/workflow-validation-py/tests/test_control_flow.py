"""ADR-024 seam: Branch, Join and For-Each rules through validate()."""

from typing import Any

from workflow_validation import ValidationContext, validate

CTX = ValidationContext()


def port(name: str, type_: str) -> dict[str, Any]:
    return {"name": name, "type": type_, "required": True}


def node(node_id: str, type_: str, config: dict[str, Any] | None = None) -> dict[str, Any]:
    category = type_.split(".")[0]
    return {
        "id": node_id,
        "type": type_,
        "category": category,
        "config": config if config is not None else {},
        "inputs": [] if type_.startswith("trigger.") else [port("payload", "any")],
        "outputs": [port("payload", "any")],
        "metadata": {"label": node_id, "description": None, "position": {"x": 0, "y": 0}},
        "execution": {"timeout_seconds": None, "max_attempts": 1, "retry_backoff_seconds": 0},
    }


def edge(
    source: str, target: str, handle: str | None = None, *, optional: bool = False
) -> dict[str, Any]:
    return {
        "id": f"{source}-{target}-{handle or 'x'}",
        "source": source,
        "target": target,
        "source_handle": handle,
        "optional": optional,
    }


def graph(nodes: list[dict[str, Any]], edges: list[dict[str, Any]]) -> dict[str, Any]:
    return {"schema_version": "1.0", "nodes": nodes, "edges": edges}


def trigger() -> dict[str, Any]:
    return node("start", "trigger.manual")


def tf(node_id: str, expression: str = "1") -> dict[str, Any]:
    return node(node_id, "action.transform", {"expression": expression})


def codes(definition: dict[str, Any]) -> set[str]:
    return {i.code.value for i in validate(definition, CTX).issues}


def for_each(
    body_nodes: list[dict[str, Any]],
    body_edges: list[dict[str, Any]],
    node_id: str = "loop",
    **config: Any,  # noqa: ANN401
) -> dict[str, Any]:
    return node(
        node_id,
        "control.for_each",
        {
            "items": "{{ payload.items }}",
            "body": {"nodes": body_nodes, "edges": body_edges},
            **config,
        },
    )


def cases_branch(*names: str) -> dict[str, Any]:
    return node(
        "br",
        "condition.branch",
        {"cases": [{"name": n, "expression": "true"} for n in names]},
    )


# --- cycles -----------------------------------------------------------------------------------


def test_a_valid_for_each_has_no_errors() -> None:
    definition = graph(
        [trigger(), for_each([tf("b1")], [])],
        [edge("start", "loop")],
    )
    assert not {
        i.code.value for i in validate(definition, CTX).issues if i.severity.value == "error"
    }


def test_a_cycle_through_a_for_each_body_is_still_rejected() -> None:
    definition = graph(
        [trigger(), for_each([tf("b1"), tf("b2")], [edge("b1", "b2"), edge("b2", "b1")])],
        [edge("start", "loop")],
    )
    assert "UNSUPPORTED_CYCLE" in codes(definition)


def test_a_top_level_cycle_is_still_rejected() -> None:
    definition = graph(
        [trigger(), tf("a"), tf("b")],
        [edge("start", "a"), edge("a", "b"), edge("b", "a")],
    )
    assert "UNSUPPORTED_CYCLE" in codes(definition)


# --- branch -----------------------------------------------------------------------------------


def test_a_branch_without_an_else_edge_is_rejected() -> None:
    definition = graph(
        [trigger(), cases_branch("big"), tf("a")],
        [edge("start", "br"), edge("br", "a", "big")],
    )
    assert "BRANCH_MISSING_ELSE" in codes(definition)


def test_a_branch_with_an_else_edge_is_valid() -> None:
    definition = graph(
        [trigger(), cases_branch("big"), tf("a"), tf("b")],
        [edge("start", "br"), edge("br", "a", "big"), edge("br", "b", "else")],
    )
    assert codes(definition) == set()


def test_duplicate_case_names_and_unknown_handles_are_rejected() -> None:
    definition = graph(
        [trigger(), cases_branch("big", "big"), tf("a"), tf("b")],
        [edge("start", "br"), edge("br", "a", "nope"), edge("br", "b", "else")],
    )
    found = codes(definition)
    assert {"BRANCH_DUPLICATE_CASE", "BRANCH_HANDLE_UNKNOWN"} <= found


def test_the_two_way_branch_form_stays_valid() -> None:
    definition = graph(
        [trigger(), node("br", "condition.branch", {"expression": "true"}), tf("a"), tf("b")],
        [edge("start", "br"), edge("br", "a", "true"), edge("br", "b", "false")],
    )
    assert codes(definition) == set()
