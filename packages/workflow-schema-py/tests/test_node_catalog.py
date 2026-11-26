"""ADR-019 seam: the schema accepts the `output` and `agent.run` node types."""

from typing import Any

import pytest
from pydantic import ValidationError

from workflow_schema import NodeCategory, WorkflowGraph

META = {"label": "n", "description": None, "position": {"x": 0, "y": 0}}


def _node(node_id: str, type_: str, category: str, config: dict[str, Any]) -> dict[str, Any]:
    return {"id": node_id, "type": type_, "category": category, "config": config, "metadata": META}


def test_output_node_is_a_node_category_and_parses() -> None:
    graph = WorkflowGraph.model_validate(
        {
            "nodes": [
                _node("t", "trigger.manual", "trigger", {}),
                _node("out", "output", "output", {}),
            ],
            "edges": [{"id": "e", "source": "t", "target": "out"}],
        }
    )
    assert graph.nodes[1].category is NodeCategory.OUTPUT


def test_agent_run_references_an_agent_version_and_takes_inputs() -> None:
    config = {
        "agent_version_id": "av-1",
        "inputs": {"text": "{{ payload.body }}", "limit": 3},
        "evaluator": None,
    }
    graph = WorkflowGraph.model_validate(
        {"nodes": [_node("a", "agent.run", "agent", config)], "edges": []}
    )
    assert graph.nodes[0].config.agent_version_id == "av-1"  # type: ignore[union-attr]


def test_agent_run_requires_an_agent_version_and_rejects_unknown_config() -> None:
    with pytest.raises(ValidationError):
        WorkflowGraph.model_validate({"nodes": [_node("a", "agent.run", "agent", {})]})
    with pytest.raises(ValidationError):
        WorkflowGraph.model_validate(
            {"nodes": [_node("a", "agent.run", "agent", {"agent_version_id": "v", "tools": []})]}
        )
