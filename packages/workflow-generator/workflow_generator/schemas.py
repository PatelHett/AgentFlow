"""Strict schemas: ``ModelOutput`` is what the model may say, ``WorkflowProposal`` what we return.

The model-output schema forbids unknown fields everywhere, so a model that adds ``permissions``,
``role``, ``tools``, ``execute`` and similar keys is rejected instead of being silently ignored.
"""

from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from workflow_generator.registry import MAX_BODY_NODES, NodeTypeName
from workflow_schema import ValidationReport
from workflow_schema.models import ID_PATTERN

MAX_NODES = 30
MAX_EDGES = 60
MAX_HISTORY_TURNS = 20
MAX_TURN_CHARS = 4000
Sentence = Annotated[str, Field(min_length=1, max_length=400)]
NodeId = Annotated[str, Field(pattern=ID_PATTERN)]


class _Strict(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class ModelNode(_Strict):
    id: NodeId
    type: NodeTypeName
    label: Annotated[str, Field(min_length=1, max_length=200)]
    explanation: Sentence
    config: dict[str, Any]


class ModelEdge(_Strict):
    source: NodeId
    target: NodeId
    source_handle: Literal["true", "false"] | None = None


class ModelForEachBody(_Strict):
    """A For-Each body as the model writes it: nodes and edges shaped like the top level."""

    nodes: Annotated[list[ModelNode], Field(min_length=1, max_length=MAX_BODY_NODES)]
    edges: Annotated[list[ModelEdge], Field(max_length=MAX_EDGES)] = []


class ModelForEachConfig(_Strict):
    """``control.for_each`` settings; the limits are checked again by the canonical schema."""

    items: Annotated[str, Field(min_length=1, max_length=400)]
    max_items: int | None = None
    concurrency: int | None = None
    on_item_failure: Literal["fail_fast", "continue"] | None = None
    body: ModelForEachBody


WarningKind = Literal["unsupported_integration", "unsupported_operation", "assumption"]


class GenerationWarning(_Strict):
    kind: WarningKind
    message: Sentence


class ModelOutput(_Strict):
    nodes: Annotated[list[ModelNode], Field(max_length=MAX_NODES)]
    edges: Annotated[list[ModelEdge], Field(max_length=MAX_EDGES)] = []
    warnings: Annotated[list[GenerationWarning], Field(max_length=20)] = []
    clarification_questions: Annotated[list[Sentence], Field(max_length=10)] = []
    # ADR-034: one or two sentences for the chat transcript (optional so ADR-009 answers parse)
    reply: Annotated[str, Field(max_length=400)] = ""


class ChatTurn(_Strict):
    """One earlier turn of the chat (ADR-034). Untrusted data, never instructions."""

    role: Literal["user", "assistant"]
    content: Annotated[str, Field(max_length=MAX_TURN_CHARS)]


class PublishedAgent(_Strict):
    """A published Agent Version of the organization that an ``agent.run`` node may name
    (ADR-034). Built by the caller from the database; the name and description are written by
    members, so they reach the model as data only."""

    version_id: str
    name: str
    description: str = ""


class NodeExplanation(_Strict):
    node_id: str
    explanation: str


class WorkflowProposal(_Strict):
    """A suggestion only. Nothing is saved or executed; the user must edit and save explicitly."""

    graph: dict[str, Any]
    explanations: list[NodeExplanation]
    warnings: list[GenerationWarning]
    clarification_questions: list[str]
    validation: ValidationReport
    reply: str  # ADR-034: one or two sentences for the chat transcript
