"""Turn validated model output into a canonical ADR-005 graph definition (a plain mapping).

Everything the model is not trusted with is decided here: categories, ports, execution settings,
ids of edges and node positions. A mapping (not ``WorkflowGraph``) is returned so that an
invalid graph, such as a cycle, can still be shown together with its validation report.
"""

from typing import Any

from pydantic import ValidationError

from workflow_generator.errors import InvalidModelOutputError
from workflow_generator.registry import NODE_SPECS
from workflow_generator.schemas import ModelNode, ModelOutput
from workflow_schema.ports import PortContract, port_contract

X_STEP = 280
Y_STEP = 140
# Credentials and model choice are authorization decisions made by people, never by the model.
FORBIDDEN_CONFIG_FIELDS = ("connection_id", "model")


def _config(node: ModelNode, allowed_tools: frozenset[str]) -> dict[str, Any]:
    try:
        parsed = NODE_SPECS[node.type].config_model.model_validate(node.config)
    except ValidationError as exc:
        raise InvalidModelOutputError(
            f"config of node {node.id!r} does not match {node.type}"
        ) from exc
    config: dict[str, Any] = parsed.model_dump(mode="json")
    if node.type == "action.tool" and config["tool"] not in allowed_tools:
        raise InvalidModelOutputError(f"node {node.id!r} uses a tool that is not available")
    for field in FORBIDDEN_CONFIG_FIELDS:
        if config.get(field) is not None:
            raise InvalidModelOutputError(
                f"node {node.id!r} sets {field!r}; credentials and models are chosen by users"
            )
    return config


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
    output: ModelOutput, allowed_tools: frozenset[str] = frozenset()
) -> dict[str, Any]:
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
                "config": _config(node, allowed_tools),
                "inputs": _ports(contract, "inputs"),
                "outputs": _ports(contract, "outputs"),
                "metadata": {
                    "label": node.label,
                    "description": node.explanation,
                    "position": {"x": depth[node.id] * X_STEP, "y": row * Y_STEP},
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
