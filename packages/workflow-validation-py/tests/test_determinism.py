"""Seam 3: identical, stably ordered output for repeated runs and shuffled node/edge order."""

import copy
import random
from typing import Any

from workflow_validation import IntegrationConnection, ValidationContext, validate


def _node(node_id: str, type_: str, category: str, config: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": node_id,
        "type": type_,
        "category": category,
        "config": config,
        "inputs": [{"name": "v", "type": "string", "required": True}],
        "outputs": [{"name": "v", "type": "object", "required": True}],
        "metadata": {"label": node_id, "description": None, "position": {"x": 0, "y": 0}},
    }


def _broken_workflow() -> dict[str, Any]:
    """Triggers several different rules at once, in several nodes."""
    transform = {"expression": "1"}
    return {
        "schema_version": "1.0",
        "nodes": [
            _node("t", "trigger.schedule", "trigger", {"cron": "bad", "timezone": "Nowhere/Land"}),
            _node("a", "action.transform", "action", transform),
            _node("b", "action.transform", "action", transform),
            _node("c", "action.http", "action", {"method": "NOPE"}),
            _node(
                "d", "action.http", "action", {"method": "GET", "url": "u", "connection_id": "x"}
            ),
            _node("island1", "action.transform", "action", transform),
            _node("island2", "action.transform", "action", transform),
        ],
        "edges": [
            {"id": "e1", "source": "t", "target": "a"},
            {"id": "e2", "source": "a", "target": "b"},
            {"id": "e3", "source": "b", "target": "a"},
            {"id": "e4", "source": "b", "target": "c"},
            {"id": "e5", "source": "c", "target": "d"},
            {"id": "e6", "source": "d", "target": "ghost"},
            {"id": "e7", "source": "ghost2", "target": "d"},
        ],
    }


CONTEXT = ValidationContext(
    connections=(IntegrationConnection(id="y", provider="p", permissions=frozenset()),)
)


def test_repeated_runs_yield_identical_output() -> None:
    definition = _broken_workflow()

    first = validate(definition, CONTEXT)
    second = validate(copy.deepcopy(definition), CONTEXT)

    assert len(first.issues) > 8
    assert first.model_dump_json() == second.model_dump_json()


def test_node_and_edge_order_does_not_change_the_output() -> None:
    baseline = validate(_broken_workflow(), CONTEXT).model_dump_json()
    rng = random.Random(7)  # noqa: S311 - deterministic shuffling in a test, not security

    for _ in range(25):
        shuffled = _broken_workflow()
        rng.shuffle(shuffled["nodes"])
        rng.shuffle(shuffled["edges"])
        assert validate(shuffled, CONTEXT).model_dump_json() == baseline


def test_issues_are_ordered_errors_first_then_by_code_node_and_edge() -> None:
    issues = validate(_broken_workflow(), CONTEXT).issues

    keys = [(i.severity != "error", i.code, i.node_id or "", i.edge_id or "") for i in issues]
    assert keys == sorted(keys)


def test_duplicate_ids_do_not_make_the_output_depend_on_array_order() -> None:
    def build() -> dict[str, Any]:
        definition = _broken_workflow()
        clash = _node("a", "action.transform", "action", {"expression": "1"})
        clash["inputs"] = [{"name": "v", "type": "number", "required": True}]
        definition["nodes"].append(clash)
        return definition

    baseline = validate(build(), CONTEXT).model_dump_json()
    rng = random.Random(11)  # noqa: S311 - deterministic shuffling in a test, not security

    for _ in range(25):
        shuffled = build()
        rng.shuffle(shuffled["nodes"])
        rng.shuffle(shuffled["edges"])
        assert validate(shuffled, CONTEXT).model_dump_json() == baseline
