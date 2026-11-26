"""Canonical workflow graph models (ADR-005).

These Pydantic models are the single source of truth: the committed JSON Schema and the
TypeScript types are generated from them. All models are frozen and reject unknown fields.
"""

from datetime import datetime
from enum import StrEnum
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

ID_PATTERN = r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$"
SCHEMA_VERSION: Literal["1.0"] = "1.0"

Identifier = Annotated[str, Field(pattern=ID_PATTERN)]


class _Model(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class NodeCategory(StrEnum):
    TRIGGER = "trigger"
    ACTION = "action"
    CONDITION = "condition"
    AGENT = "agent"
    OUTPUT = "output"
    CONTROL = "control"


class DataType(StrEnum):
    STRING = "string"
    NUMBER = "number"
    INTEGER = "integer"
    BOOLEAN = "boolean"
    OBJECT = "object"
    ARRAY = "array"
    ANY = "any"


class PortField(_Model):
    """One typed field of a node's input or output contract."""

    name: Identifier
    type: DataType
    required: bool = True


class Position(_Model):
    x: float
    y: float


class NodeMetadata(_Model):
    label: Annotated[str, Field(min_length=1, max_length=200)]
    description: str | None = None
    position: Position


class ExecutionConfig(_Model):
    timeout_seconds: Annotated[int, Field(gt=0)] | None = None
    max_attempts: Annotated[int, Field(ge=1, le=10)] = 1
    retry_backoff_seconds: Annotated[int, Field(ge=0)] = 0


class ManualTriggerConfig(_Model):
    pass


class WebhookTriggerConfig(_Model):
    """No settings: the webhook itself (URL, secret, limits) is managed by the API (ADR-028)."""


class ScheduleTriggerConfig(_Model):
    cron: Annotated[str, Field(min_length=1)]
    timezone: Annotated[str, Field(min_length=1)] = "UTC"


class HttpActionConfig(_Model):
    method: Literal["GET", "POST", "PUT", "PATCH", "DELETE"]
    url: Annotated[str, Field(min_length=1)]
    connection_id: Identifier | None = None


TOOL_NAME_PATTERN = r"^[a-z][a-z0-9_]*(\.[a-z][a-z0-9_]*)+$"


class ToolActionConfig(_Model):
    """Run a registered tool (ADR-012). A tool is code registered by the platform, never data.

    ``arguments`` maps argument names to literal values, or to ``{"expr": "<expression>"}`` which
    the worker evaluates against the upstream data before the call.
    """

    tool: Annotated[str, Field(pattern=TOOL_NAME_PATTERN)]
    arguments: dict[str, Any] = Field(default_factory=dict)
    connection_id: Identifier | None = None


class TransformActionConfig(_Model):
    expression: Annotated[str, Field(min_length=1)]


CASE_NAME_PATTERN = r"^[a-z][a-z0-9_]{0,31}$"
MAX_BRANCH_CASES = 10
MAX_FOR_EACH_ITEMS = 100
DEFAULT_FOR_EACH_ITEMS = 20
MAX_FOR_EACH_CONCURRENCY = 5
MAX_BODY_NODES = 20


class BranchCase(_Model):
    """One case of a Branch (ADR-024): the edge handle is ``name``; ``else`` is reserved."""

    name: Annotated[str, Field(pattern=CASE_NAME_PATTERN)]
    expression: Annotated[str, Field(min_length=1)]


class BranchConditionConfig(_Model):
    """Either the two-way form (``expression``: handles ``true``/``false``) or, ADR-024, ordered
    ``cases`` evaluated top to bottom with a mandatory ``else`` edge."""

    expression: Annotated[str, Field(min_length=1)] | None = Field(
        default=None, exclude_if=lambda v: v is None
    )
    # 1 to MAX_BRANCH_CASES cases, checked below (a JSON Schema item bound would become a huge
    # tuple union in the generated TypeScript)
    cases: tuple[BranchCase, ...] | None = Field(default=None, exclude_if=lambda v: v is None)

    @model_validator(mode="after")
    def _one_form(self) -> "BranchConditionConfig":
        if (self.expression is None) == (self.cases is None):
            raise ValueError("a Branch needs either expression or cases, not both and not none")
        if self.cases is not None and not 1 <= len(self.cases) <= MAX_BRANCH_CASES:
            raise ValueError(f"a Branch has 1 to {MAX_BRANCH_CASES} cases")
        return self


class JoinConfig(_Model):
    """``all`` waits for every path, ``any`` for the first completed one, ``optional`` tolerates
    failed or skipped paths on edges marked optional (ADR-024)."""

    policy: Literal["all", "any", "optional"] = "all"


class LlmAgentConfig(_Model):
    prompt: Annotated[str, Field(min_length=1)]
    model: str | None = None
    connection_id: Identifier | None = None


class HumanApprovalConfig(_Model):
    prompt: Annotated[str, Field(min_length=1)]


class EvaluatorConfig(_Model):
    """ADR-027: a bounded retry inside the Node, not a graph cycle. ``rubric`` is trusted text of
    1 byte to 4 KiB (checked by the validator as RUBRIC_INVALID); ``max_attempts`` counts the first
    run of the Agent."""

    agent_version_id: Annotated[str, Field(min_length=1)]
    rubric: str
    max_attempts: Annotated[int, Field(ge=1, le=3)] = 2
    on_exhausted: Literal["fail", "return_last"] = "fail"


class AgentRunConfig(_Model):
    """Run an immutable Agent Version (ADR-019, ADR-020), never the live Agent.

    ``inputs`` maps input names to literals or References (``{{ nodes.<id>.output.<port> }}``).
    The Node holds no Tool list: the Agent Version decides. ``evaluator`` is defined by ADR-027.
    """

    agent_version_id: Annotated[str, Field(min_length=1)]
    inputs: dict[str, Any] = Field(default_factory=dict)
    evaluator: EvaluatorConfig | None = None


class ForEachBody(_Model):
    """The fixed sub-graph of a For-Each (ADR-024): validated like a graph, stored in the Node."""

    nodes: tuple["WorkflowNode", ...]
    edges: tuple["WorkflowEdge", ...] = ()


class ForEachConfig(_Model):
    items: Annotated[str, Field(min_length=1)]
    max_items: Annotated[int, Field(ge=1, le=MAX_FOR_EACH_ITEMS)] = DEFAULT_FOR_EACH_ITEMS
    concurrency: Annotated[int, Field(ge=1, le=MAX_FOR_EACH_CONCURRENCY)] = 1
    on_item_failure: Literal["fail_fast", "continue"] = "fail_fast"
    body: ForEachBody


class OutputConfig(_Model):
    """The ``output`` node names the Execution result (ADR-019): it has no configuration."""


class _NodeBase(_Model):
    id: Identifier
    inputs: tuple[PortField, ...] = ()
    outputs: tuple[PortField, ...] = ()
    metadata: NodeMetadata
    execution: ExecutionConfig = ExecutionConfig()


class ManualTriggerNode(_NodeBase):
    type: Literal["trigger.manual"]
    category: Literal[NodeCategory.TRIGGER]
    config: ManualTriggerConfig


class ScheduleTriggerNode(_NodeBase):
    type: Literal["trigger.schedule"]
    category: Literal[NodeCategory.TRIGGER]
    config: ScheduleTriggerConfig


class WebhookTriggerNode(_NodeBase):
    type: Literal["trigger.webhook"]
    category: Literal[NodeCategory.TRIGGER]
    config: WebhookTriggerConfig


class HttpActionNode(_NodeBase):
    type: Literal["action.http"]
    category: Literal[NodeCategory.ACTION]
    config: HttpActionConfig


class ToolActionNode(_NodeBase):
    type: Literal["action.tool"]
    category: Literal[NodeCategory.ACTION]
    config: ToolActionConfig


class TransformActionNode(_NodeBase):
    type: Literal["action.transform"]
    category: Literal[NodeCategory.ACTION]
    config: TransformActionConfig


class BranchConditionNode(_NodeBase):
    type: Literal["condition.branch"]
    category: Literal[NodeCategory.CONDITION]
    config: BranchConditionConfig


class LlmAgentNode(_NodeBase):
    type: Literal["agent.llm"]
    category: Literal[NodeCategory.AGENT]
    config: LlmAgentConfig


class HumanApprovalNode(_NodeBase):
    """Human approval gate. Categorised as an action: it performs a side effect (a request)."""

    type: Literal["approval.human"]
    category: Literal[NodeCategory.ACTION]
    config: HumanApprovalConfig


class AgentRunNode(_NodeBase):
    type: Literal["agent.run"]
    category: Literal[NodeCategory.AGENT]
    config: AgentRunConfig


class JoinNode(_NodeBase):
    type: Literal["control.join"]
    category: Literal[NodeCategory.CONTROL]
    config: JoinConfig


class ForEachNode(_NodeBase):
    type: Literal["control.for_each"]
    category: Literal[NodeCategory.CONTROL]
    config: ForEachConfig


class OutputNode(_NodeBase):
    type: Literal["output"]
    category: Literal[NodeCategory.OUTPUT]
    config: OutputConfig


WorkflowNode = Annotated[
    ManualTriggerNode
    | ScheduleTriggerNode
    | WebhookTriggerNode
    | HttpActionNode
    | ToolActionNode
    | TransformActionNode
    | BranchConditionNode
    | LlmAgentNode
    | HumanApprovalNode
    | AgentRunNode
    | JoinNode
    | ForEachNode
    | OutputNode,
    Field(discriminator="type"),
]


class WorkflowEdge(_Model):
    id: Identifier
    source: Identifier
    target: Identifier
    source_handle: str | None = None
    optional: Annotated[bool, Field(exclude_if=lambda v: v is False)] = (
        False  # ADR-024: a failed or skipped optional path does not fail a Join
    )


class WorkflowGraph(_Model):
    schema_version: Literal["1.0"] = SCHEMA_VERSION
    nodes: tuple[WorkflowNode, ...]
    edges: tuple[WorkflowEdge, ...] = ()

    @model_validator(mode="after")
    def _check_graph(self) -> "WorkflowGraph":
        node_ids = [node.id for node in self.nodes]
        if len(set(node_ids)) != len(node_ids):
            raise ValueError("duplicate node ids")
        edge_ids = [edge.id for edge in self.edges]
        if len(set(edge_ids)) != len(edge_ids):
            raise ValueError("duplicate edge ids")
        known = set(node_ids)
        for edge in self.edges:
            if edge.source not in known or edge.target not in known:
                raise ValueError(f"edge {edge.id!r} references an unknown node")
        if _has_cycle(node_ids, self.edges):
            raise ValueError("graph contains a cycle (cycles are not supported in the MVP)")
        return self


def _has_cycle(node_ids: list[str], edges: tuple[WorkflowEdge, ...]) -> bool:
    """Kahn's algorithm: the graph is acyclic iff every node can be topologically removed."""
    indegree = dict.fromkeys(node_ids, 0)
    successors: dict[str, list[str]] = {node_id: [] for node_id in node_ids}
    for edge in edges:
        indegree[edge.target] += 1
        successors[edge.source].append(edge.target)
    ready = [node_id for node_id, degree in indegree.items() if degree == 0]
    removed = 0
    while ready:
        current = ready.pop()
        removed += 1
        for nxt in successors[current]:
            indegree[nxt] -= 1
            if indegree[nxt] == 0:
                ready.append(nxt)
    return removed != len(node_ids)


ForEachBody.model_rebuild()
ForEachConfig.model_rebuild()
ForEachNode.model_rebuild()


class WorkflowVersion(_Model):
    """Immutable snapshot of a workflow graph at a version number."""

    workflow_id: Identifier
    version: Annotated[int, Field(ge=1)]
    graph: WorkflowGraph
    created_at: datetime


class InvalidVersionUpdateError(ValueError):
    """A candidate version is not a valid successor of the current version."""


def validate_version_update(current: WorkflowVersion, candidate: WorkflowVersion) -> None:
    """Accept only the next sequential version of the same workflow, never moving back in time.

    Snapshots are immutable, so an "update" always creates a new version; it can never replace
    or skip one.
    """
    if candidate.workflow_id != current.workflow_id:
        raise InvalidVersionUpdateError("version belongs to a different workflow")
    if candidate.version != current.version + 1:
        raise InvalidVersionUpdateError(
            f"expected version {current.version + 1}, got {candidate.version}"
        )
    if candidate.created_at < current.created_at:
        raise InvalidVersionUpdateError("new version is older than the current version")
