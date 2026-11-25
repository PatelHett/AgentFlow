"""Seam 1: Python model validation (ADR-005)."""

import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from workflow_schema import WorkflowGraph

FIXTURES = Path(__file__).resolve().parents[2] / "workflow-schema" / "fixtures"
VALID = sorted((FIXTURES / "valid").glob("*.json"))


@pytest.mark.parametrize("path", VALID, ids=lambda p: p.stem)
def test_valid_graph_deserializes(path: Path) -> None:
    graph = WorkflowGraph.model_validate_json(path.read_text())
    assert len(graph.nodes) == len(json.loads(path.read_text())["nodes"])


def _invalid(kind: str) -> list[Path]:
    return sorted((FIXTURES / "invalid" / kind).glob("*.json"))


@pytest.mark.parametrize("path", _invalid("structural"), ids=lambda p: p.stem)
def test_structurally_invalid_graph_is_rejected(path: Path) -> None:
    with pytest.raises(ValidationError):
        WorkflowGraph.model_validate_json(path.read_text())


@pytest.mark.parametrize("path", _invalid("semantic"), ids=lambda p: p.stem)
def test_semantically_invalid_graph_is_rejected(path: Path) -> None:
    with pytest.raises(ValidationError):
        WorkflowGraph.model_validate_json(path.read_text())


@pytest.mark.parametrize("path", VALID, ids=lambda p: p.stem)
def test_round_trip_preserves_data(path: Path) -> None:
    original = json.loads(path.read_text())
    graph = WorkflowGraph.model_validate_json(path.read_text())
    serialized = graph.model_dump_json()
    assert json.loads(serialized) == original
    assert WorkflowGraph.model_validate_json(serialized) == graph
