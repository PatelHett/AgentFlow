"""Multi-turn revisions (ADR-034): a node the model left unchanged keeps its canvas id.

The model is asked to reuse ids, and this is the deterministic backstop: a proposed node whose id
is new but which has the same type, label and configuration as exactly one canvas node that no
proposed node already claims gets that canvas node's id back (edges and References follow).
"""

import json
import re
from collections.abc import Mapping
from typing import Any

from workflow_generator.schemas import ModelEdge, ModelNode, ModelOutput


def _signature(type_: object, label: object, config: object) -> str:
    return json.dumps([type_, label, config], sort_keys=True, default=str)


def _canvas_signatures(current: Mapping[str, Any]) -> dict[str, list[str]]:
    by_signature: dict[str, list[str]] = {}
    nodes = current.get("nodes")
    for raw in nodes if isinstance(nodes, list) else []:
        if not isinstance(raw, Mapping) or not isinstance(raw.get("id"), str):
            continue
        metadata = raw.get("metadata")
        label = metadata.get("label") if isinstance(metadata, Mapping) else None
        key = _signature(raw.get("type"), label, raw.get("config"))
        by_signature.setdefault(key, []).append(raw["id"])
    return by_signature


def _rename_references(value: Any, renames: Mapping[str, str]) -> Any:  # noqa: ANN401
    if isinstance(value, str):
        for new, old in renames.items():
            value = re.sub(rf"(nodes\.){re.escape(new)}(?=\.)", rf"\g<1>{old}", value)
        return value
    if isinstance(value, Mapping):
        return {k: _rename_references(v, renames) for k, v in value.items()}
    if isinstance(value, list):
        return [_rename_references(v, renames) for v in value]
    return value


def keep_unchanged_ids(output: ModelOutput, current: Mapping[str, Any] | None) -> ModelOutput:
    if not current:
        return output
    canvas = _canvas_signatures(current)
    canvas_ids = {i for ids in canvas.values() for i in ids}
    proposed = {n.id for n in output.nodes}
    renames: dict[str, str] = {}
    for node in output.nodes:
        if node.id in canvas_ids:
            continue
        candidates = [
            i
            for i in canvas.get(_signature(node.type, node.label, node.config), [])
            if i not in proposed and i not in renames.values()
        ]
        if len(candidates) == 1:
            renames[node.id] = candidates[0]
    if not renames:
        return output
    nodes = [
        ModelNode(
            id=renames.get(n.id, n.id),
            type=n.type,
            label=n.label,
            explanation=n.explanation,
            config=_rename_references(n.config, renames),
        )
        for n in output.nodes
    ]
    edges = [
        ModelEdge(
            source=renames.get(e.source, e.source),
            target=renames.get(e.target, e.target),
            source_handle=e.source_handle,
        )
        for e in output.edges
    ]
    return output.model_copy(update={"nodes": nodes, "edges": edges})
