"""Turn validated model output into a canonical ADR-005 graph definition (a plain mapping).

Everything the model is not trusted with is decided here: categories, ports, execution settings,
ids of edges and node positions. A mapping (not ``WorkflowGraph``) is returned so that an
invalid graph, such as a cycle, can still be shown together with its validation report.
"""

from collections.abc import Mapping, Sequence
from typing import Any

from pydantic import ValidationError

from workflow_generator.errors import InvalidModelOutputError
from workflow_generator.registry import BODY_NODE_TYPES, FOR_EACH, NODE_SPECS
from workflow_generator.rules import Allowances, check_config
from workflow_generator.schemas import (
    MAX_NODES,
    ModelEdge,
    ModelForEachConfig,
    ModelNode,
    ModelOutput,
)
from workflow_schema.ports import PortContract, port_contract

X_STEP = 280
Y_STEP = 140


def _config(
    node_id: str, node_type: str, raw: Mapping[str, Any], allow: Allowances
) -> dict[str, Any]:
    try:
        return check_config(node_type, raw, allow)
    except InvalidModelOutputError as exc:
        raise InvalidModelOutputError(f"node {node_id!r}: {exc}") from exc


def _kept_positions(previous: Mapping[str, Any] | None) -> dict[str, dict[str, float]]:
    """Positions of the canvas nodes (ADR-034): a revised node stays where the person put it."""
    nodes = previous.get("nodes") if isinstance(previous, Mapping) else None
    kept: dict[str, dict[str, float]] = {}
    for raw in nodes if isinstance(nodes, list) else []:
        metadata = raw.get("metadata") if isinstance(raw, Mapping) else None
        position = metadata.get("position") if isinstance(metadata, Mapping) else None
        if isinstance(position, Mapping) and isinstance(raw.get("id"), str):
            x, y = position.get("x"), position.get("y")
            if isinstance(x, int | float) and isinstance(y, int | float):
                kept[raw["id"]] = {"x": x, "y": y}
    return kept


def _depths(nodes: Sequence[ModelNode], edges: Sequence[ModelEdge]) -> dict[str, int]:
    """Longest distance from a root; nodes on a cycle stay at depth 0 (it is reported anyway)."""
    ids = [n.id for n in nodes]
    known = set(ids)
    depth = dict.fromkeys(ids, 0)
    pairs = [(e.source, e.target) for e in edges if e.source in known and e.target in known]
    indegree = dict.fromkeys(ids, 0)
    for _, target in pairs:
        indegree[target] += 1
    ready = [i for i in ids if indegree[i] == 0]
    while ready:
        current = ready.pop()
        for source, target in pairs:
            if source == current:
                depth[target] = max(depth[target], depth[current] + 1)
                indegree[target] -= 1
                if indegree[target] == 0:
                    ready.append(target)
    return depth


def _for_each_settings(node: ModelNode) -> ModelForEachConfig:
    try:
        return ModelForEachConfig.model_validate(node.config)
    except ValidationError as exc:
        raise InvalidModelOutputError(
            f"node {node.id!r}: the settings do not match {FOR_EACH}"
        ) from exc


def _all_ids(nodes: Sequence[ModelNode]) -> list[str]:
    """Every node id, For-Each bodies included (ids are unique across the whole graph)."""
    ids: list[str] = []
    for node in nodes:
        ids.append(node.id)
        if node.type == FOR_EACH:
            ids.extend(n.id for n in _for_each_settings(node).body.nodes)
    return ids


def _for_each_config(node: ModelNode, allow: Allowances) -> dict[str, Any]:
    settings = _for_each_settings(node)
    for inner in settings.body.nodes:
        if inner.type not in BODY_NODE_TYPES:
            raise InvalidModelOutputError(
                f"node {inner.id!r}: this node type cannot sit inside a For-Each body"
            )
    body_nodes, body_edges = _level(
        settings.body.nodes, settings.body.edges, allow, {}, edge_prefix=f"{node.id}-edge"
    )
    raw: dict[str, Any] = {
        "items": settings.items,
        **settings.model_dump(
            include={"max_items", "concurrency", "on_item_failure"}, exclude_none=True
        ),
        "body": {"nodes": body_nodes, "edges": body_edges},
    }
    return _config(node.id, FOR_EACH, raw, allow)


def _level(
    model_nodes: Sequence[ModelNode],
    model_edges: Sequence[ModelEdge],
    allow: Allowances,
    kept: Mapping[str, dict[str, float]],
    edge_prefix: str = "edge",
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Canonical nodes and edges of one level: the top-level graph or one For-Each body."""
    depth = _depths(model_nodes, model_edges)
    rows: dict[int, int] = {}
    nodes: list[dict[str, Any]] = []
    for node in model_nodes:
        spec = NODE_SPECS[node.type]
        row = rows.get(depth[node.id], 0)
        rows[depth[node.id]] = row + 1
        contract = port_contract(node.type)
        config = (
            _for_each_config(node, allow)
            if node.type == FOR_EACH
            else _config(node.id, node.type, node.config, allow)
        )
        nodes.append(
            {
                "id": node.id,
                "type": node.type,
                "category": spec.category.value,
                "config": config,
                "inputs": _ports(contract, "inputs"),
                "outputs": _ports(contract, "outputs"),
                "metadata": {
                    "label": node.label,
                    "description": node.explanation,
                    "position": kept.get(node.id)
                    or {"x": depth[node.id] * X_STEP, "y": row * Y_STEP},
                },
                "execution": {
                    "timeout_seconds": None,
                    "max_attempts": 1,
                    "retry_backoff_seconds": 0,
                },
            }
        )
    edges = [
        {
            "id": f"{edge_prefix}-{i}",
            "source": e.source,
            "target": e.target,
            "source_handle": e.source_handle,
        }
        for i, e in enumerate(model_edges, start=1)
    ]
    return nodes, edges


def assemble_graph(
    output: ModelOutput,
    allow: Allowances | None = None,
    previous: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    allow = allow or Allowances()
    ids = _all_ids(output.nodes)
    if len(ids) > MAX_NODES:
        raise InvalidModelOutputError(f"the proposal has more than {MAX_NODES} nodes")
    if len(set(ids)) != len(ids):
        raise InvalidModelOutputError("two nodes share an id")
    nodes, edges = _level(output.nodes, output.edges, allow, _kept_positions(previous))
    return {"schema_version": "1.0", "nodes": nodes, "edges": edges}


def all_nodes(graph: Mapping[str, Any]) -> list[dict[str, Any]]:
    """The assembled nodes, each For-Each body's nodes right after their For-Each."""
    found: list[dict[str, Any]] = []
    for node in graph["nodes"]:
        found.append(node)
        if node["type"] == FOR_EACH:
            found.extend(node["config"]["body"]["nodes"])
    return found


def _ports(contract: PortContract, side: str) -> list[dict[str, Any]]:
    """Ports come from the canonical contract (``workflow_schema.ports``), never from the model."""
    fields = contract.inputs if side == "inputs" else contract.outputs
    return [p.model_dump(mode="json") for p in fields]
