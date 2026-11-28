from typing import Annotated, Any, Literal

from pydantic import BaseModel, Field, StringConstraints, field_validator

from workflow_generator.field_fill import MAX_INSTRUCTION_CHARS
from workflow_generator.generator import MAX_DESCRIPTION_CHARS
from workflow_generator.schemas import MAX_HISTORY_TURNS, MAX_TURN_CHARS

MAX_GRAPH_NODES = 100
MAX_GRAPH_EDGES = 300
MAX_CONFIG_KEYS = 50


def _check_graph(graph: dict[str, Any] | None) -> dict[str, Any] | None:
    """The canvas is accepted as it is (it may be half-filled and invalid); only its shape and
    size are checked here. Everything in it is untrusted data for the model."""
    if graph is None:
        return None
    nodes, edges = graph.get("nodes", []), graph.get("edges", [])
    if not isinstance(nodes, list) or not isinstance(edges, list):
        raise ValueError("a graph has a nodes list and an edges list")
    if len(nodes) > MAX_GRAPH_NODES or len(edges) > MAX_GRAPH_EDGES:
        raise ValueError(f"a graph has at most {MAX_GRAPH_NODES} nodes and {MAX_GRAPH_EDGES} edges")
    if not all(isinstance(n, dict) for n in nodes) or not all(isinstance(e, dict) for e in edges):
        raise ValueError("graph nodes and edges are objects")
    return graph


class ChatTurnIn(BaseModel):
    role: Literal["user", "assistant"]
    content: Annotated[str, StringConstraints(max_length=MAX_TURN_CHARS)]


class GenerateWorkflowRequest(BaseModel):
    """ADR-009 request, extended by ADR-034 (``history``, ``current_graph``); the one-field
    ``{"description"}`` request keeps working."""

    description: Annotated[
        str,
        StringConstraints(strip_whitespace=True, min_length=1, max_length=MAX_DESCRIPTION_CHARS),
    ]
    history: Annotated[list[ChatTurnIn], Field(max_length=MAX_HISTORY_TURNS)] = []
    current_graph: dict[str, Any] | None = None

    @field_validator("current_graph")
    @classmethod
    def _graph(cls, value: dict[str, Any] | None) -> dict[str, Any] | None:
        return _check_graph(value)


class SuggestConfigRequest(BaseModel):
    """ADR-034 field fill: one node's settings from an instruction."""

    node_type: Annotated[str, StringConstraints(min_length=1, max_length=64)]
    node_id: Annotated[str, StringConstraints(min_length=1, max_length=64)]
    instruction: Annotated[
        str,
        StringConstraints(strip_whitespace=True, min_length=1, max_length=MAX_INSTRUCTION_CHARS),
    ]
    current_config: Annotated[dict[str, Any], Field(max_length=MAX_CONFIG_KEYS)] = {}
    graph: dict[str, Any]

    @field_validator("graph")
    @classmethod
    def _graph(cls, value: dict[str, Any]) -> dict[str, Any]:
        _check_graph(value)
        return value
