"""Malformed nodes/edges must be reported, never silently dropped (review finding 1)."""

from typing import Any

from workflow_validation import ValidationContext, validate

NO_CONTEXT = ValidationContext()


def _node(node_id: str, type_: str, category: str, config: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": node_id,
        "type": type_,
        "category": category,
        "config": config,
        "inputs": [],
        "outputs": [],
        "metadata": {"label": node_id, "description": None, "position": {"x": 0, "y": 0}},
        "execution": {"timeout_seconds": None, "max_attempts": 1, "retry_backoff_seconds": 0},
    }


def _trigger(node_id: str = "t") -> dict[str, Any]:
    return _node(node_id, "trigger.manual", "trigger", {})


def _transform(node_id: str = "a") -> dict[str, Any]:
    return _node(node_id, "action.transform", "action", {"expression": "1"})


def _wf(nodes: Any, edges: Any) -> dict[str, Any]:  # noqa: ANN401
    return {"schema_version": "1.0", "nodes": nodes, "edges": edges}


def test_non_mapping_nodes_and_edges_are_errors() -> None:
    definition = _wf(
        [_trigger(), "junk", _transform()],
        [{"id": "e1", "source": "t", "target": "a"}, "junk"],
    )

    report = validate(definition, NO_CONTEXT)

    assert report.valid is False
    assert [i.code.value for i in report.issues].count("MALFORMED_ENTRY") == 2


def test_node_without_id_is_a_missing_required_field() -> None:
    nameless = _transform("x")
    del nameless["id"]

    report = validate(_wf([_trigger(), nameless], []), NO_CONTEXT)

    assert report.valid is False
    assert any(
        i.code.value == "MISSING_REQUIRED_FIELD" and "id" in i.message for i in report.issues
    )


def test_edge_missing_id_source_or_target_is_reported() -> None:
    definition = _wf(
        [_trigger(), _transform()],
        [{"id": "e1", "source": "t"}, {"source": "t", "target": "a"}],
    )

    report = validate(definition, NO_CONTEXT)

    messages = [i.message for i in report.issues if i.code.value == "MISSING_REQUIRED_FIELD"]
    assert report.valid is False
    assert any("target" in m for m in messages)
    assert any("'id'" in m for m in messages)


def test_non_list_nodes_or_edges_are_errors() -> None:
    report = validate({"nodes": "nope", "edges": {}}, NO_CONTEXT)

    assert report.valid is False
    assert [i.code.value for i in report.issues].count("MALFORMED_ENTRY") >= 2
