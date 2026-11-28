"""Turn validated model output into a canonical ADR-005 graph definition (a plain mapping).

Everything the model is not trusted with is decided here: categories, ports, execution settings,
ids of edges and node positions. A mapping (not ``WorkflowGraph``) is returned so that an
invalid graph, such as a cycle, can still be shown together with its validation report.
"""

from collections.abc import Mapping
from typing import Any

from workflow_generator.errors import InvalidModelOutputError
from workflow_generator.registry import NODE_SPECS
from workflow_generator.rules import Allowances, check_config
from workflow_generator.schemas import ModelNode, ModelOutput
from workflow_schema.ports import PortContract, port_contract

X_STEP = 280
Y_STEP = 140


def _config(node: ModelNode, allow: Allowances) -> dict[str, Any]:
    try:
        return check_config(node.type, node.config, allow)
    except InvalidModelOutputError as exc:
        raise InvalidModelOutputError(f"node {node.id!r}: {exc}") from exc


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


def _depths(output: ModelOutput) -> dict[str, int]:
    """Longest distance from a root; nodes on a cycle stay at depth 0 (it is reported anyway)."""
    ids = [n.id for n in output.nodes]
    known = set(ids)
    depth = dict.fromkeys(ids, 0)
    edges = [(e.source, e.target) for e in output.edges if e.source in known and e.target in known]
    indegree = dict.fromkeys(ids, 0)
    for _, target in edges:
        indegree[target] += 1
    ready = [i for i in ids if indegree[i] == 0]
    while ready:
        current = ready.pop()
        for source, target in edges:
            if source == current:
                depth[target] = max(depth[target], depth[current] + 1)
                indegree[target] -= 1
                if indegree[target] == 0:
                    ready.append(target)
    return depth


def assemble_graph(
    output: ModelOutput,
    allow: Allowances | None = None,
    previous: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    allow = allow or Allowances()
    kept = _kept_positions(previous)
    depth = _depths(output)
    rows: dict[int, int] = {}
    nodes: list[dict[str, Any]] = []
    for node in output.nodes:
        spec = NODE_SPECS[node.type]
        row = rows.get(depth[node.id], 0)
        rows[depth[node.id]] = row + 1
        contract = port_contract(node.type)
        nodes.append(
            {
                "id": node.id,
                "type": node.type,
                "category": spec.category.value,
                "config": _config(node, allow),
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
            "id": f"edge-{i}",
            "source": e.source,
            "target": e.target,
            "source_handle": e.source_handle,
        }
        for i, e in enumerate(output.edges, start=1)
    ]
    return {"schema_version": "1.0", "nodes": nodes, "edges": edges}


def _ports(contract: PortContract, side: str) -> list[dict[str, Any]]:
    """Ports come from the canonical contract (``workflow_schema.ports``), never from the model."""
    fields = contract.inputs if side == "inputs" else contract.outputs
    return [p.model_dump(mode="json") for p in fields]
