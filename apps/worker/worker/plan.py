"""Pure execution planning: turn a validated graph into an ordered, serializable plan.

No I/O and no randomness, so it is safe to call from workflow code (deterministic on replay).
"""

from collections.abc import Mapping
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from worker.references import nodes_read_by
from workflow_validation.references import declared_ports


class PlanNode(BaseModel):
    model_config = ConfigDict(frozen=True)

    id: str
    type: str
    config: dict[str, Any]
    timeout_seconds: int | None = None
    max_attempts: int = 1
    retry_backoff_seconds: int = 0
    # ADR-019: nodes whose outputs this node reads by reference, and the declared type of the
    # referenced ports ("<node>.<port>" -> type) for the run-time type check.
    reads: list[str] = Field(default_factory=list)
    port_types: dict[str, str] = Field(default_factory=dict)


class PlanEdge(BaseModel):
    model_config = ConfigDict(frozen=True)

    source: str
    target: str
    handle: str | None = None


class ExecutionPlan(BaseModel):
    model_config = ConfigDict(frozen=True)

    nodes: list[PlanNode]  # topological order, ties broken by definition order
    edges: list[PlanEdge]
    entry_ids: list[str]  # the trigger nodes this execution starts from


def build_plan(definition: Mapping[str, Any], trigger_type: str) -> ExecutionPlan:
    raw_nodes: list[Mapping[str, Any]] = list(definition["nodes"])
    raw_edges: list[Mapping[str, Any]] = list(definition.get("edges", []))
    edges = [
        PlanEdge(source=e["source"], target=e["target"], handle=e.get("source_handle"))
        for e in raw_edges
    ]
    by_id = {n["id"]: n for n in raw_nodes}
    indegree = dict.fromkeys(by_id, 0)
    for e in edges:
        indegree[e.target] += 1
    ordered: list[str] = []
    ready = [n["id"] for n in raw_nodes if indegree[n["id"]] == 0]
    while ready:
        current = ready.pop(0)
        ordered.append(current)
        for e in edges:
            if e.source == current:
                indegree[e.target] -= 1
                if indegree[e.target] == 0:
                    ready.append(e.target)
    nodes = []
    for node_id in ordered:
        raw = by_id[node_id]
        execution = raw.get("execution") or {}
        config = dict(raw.get("config") or {})
        reads = [r for r in nodes_read_by(raw["type"], config) if r in by_id]
        nodes.append(
            PlanNode(
                id=node_id,
                type=raw["type"],
                config=config,
                reads=reads,
                port_types={
                    f"{read}.{port}": port_type
                    for read in reads
                    for port, port_type in (declared_ports(by_id[read]) or {}).items()
                },
                timeout_seconds=execution.get("timeout_seconds"),
                max_attempts=execution.get("max_attempts", 1),
                retry_backoff_seconds=execution.get("retry_backoff_seconds", 0),
            )
        )
    triggers = [n for n in nodes if n.type.startswith("trigger.")]
    matching = [n for n in triggers if n.type == f"trigger.{trigger_type}"]
    # A manual "run now" of a scheduled-only workflow starts from its trigger(s) as well.
    entry = matching or triggers
    return ExecutionPlan(nodes=nodes, edges=edges, entry_ids=[n.id for n in entry])


def live_sources(
    plan: ExecutionPlan, node_id: str, executed: set[str], branches: Mapping[str, str | None]
) -> list[str]:
    """Executed predecessors whose edge into ``node_id`` is taken (branch handles must match)."""
    sources: list[str] = []
    for e in plan.edges:
        if e.target != node_id or e.source not in executed:
            continue
        chosen = branches.get(e.source)
        if e.handle is None or chosen is None or e.handle == chosen:
            sources.append(e.source)
    return sources
