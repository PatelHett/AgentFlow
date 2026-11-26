"""Pure execution planning: turn a validated graph into an ordered, serializable plan.

No I/O and no randomness, so it is safe to call from workflow code (deterministic on replay).
Ordering is deterministic (ADR-024): the topological order breaks ties by node id and edges are
kept in edge-id order. A For-Each carries its body as a nested plan.
"""

import heapq
from collections.abc import Mapping
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from worker.references import nodes_read_by
from workflow_validation.control_flow import FOR_EACH, JOIN, body_of, flatten
from workflow_validation.references import declared_ports

FOR_EACH_TYPE = FOR_EACH
JOIN_TYPE = JOIN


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
    # ADR-024: the body of a For-Each node (its config holds everything but the body)
    body: "ExecutionPlan | None" = None


class PlanEdge(BaseModel):
    model_config = ConfigDict(frozen=True)

    source: str
    target: str
    handle: str | None = None
    id: str = ""
    optional: bool = False  # ADR-024: only meaningful on an edge into a Join


class ExecutionPlan(BaseModel):
    model_config = ConfigDict(frozen=True)

    nodes: list[PlanNode]  # topological order, ties broken by node id
    edges: list[PlanEdge]  # in edge-id order
    entry_ids: list[str]  # the nodes an execution (or one iteration) starts from
    exit_ids: list[str] = Field(default_factory=list)  # a For-Each body's exit node


PlanNode.model_rebuild()


def _ordered(raw_nodes: list[Mapping[str, Any]], edges: list[PlanEdge]) -> list[str]:
    ids = [n["id"] for n in raw_nodes]
    indegree = dict.fromkeys(ids, 0)
    successors: dict[str, list[str]] = {i: [] for i in ids}
    for e in edges:
        indegree[e.target] += 1
        successors[e.source].append(e.target)
    ready = [i for i in ids if indegree[i] == 0]
    heapq.heapify(ready)
    ordered: list[str] = []
    while ready:
        current = heapq.heappop(ready)
        ordered.append(current)
        for target in successors[current]:
            indegree[target] -= 1
            if indegree[target] == 0:
                heapq.heappush(ready, target)
    return ordered


def _plan_edges(raw_edges: list[Mapping[str, Any]], known: set[str]) -> list[PlanEdge]:
    edges = [
        PlanEdge(
            source=e["source"],
            target=e["target"],
            handle=e.get("source_handle"),
            id=str(e.get("id", "")),
            optional=bool(e.get("optional", False)),
        )
        for e in raw_edges
        if e["source"] in known and e["target"] in known
    ]
    return sorted(edges, key=lambda e: e.id)


def _plan_level(
    raw_nodes: list[Mapping[str, Any]],
    raw_edges: list[Mapping[str, Any]],
    by_id: Mapping[str, Mapping[str, Any]],
) -> tuple[list[PlanNode], list[PlanEdge]]:
    edges = _plan_edges(raw_edges, {n["id"] for n in raw_nodes})
    nodes: list[PlanNode] = []
    level = {n["id"]: n for n in raw_nodes}
    for node_id in _ordered(raw_nodes, edges):
        raw = level[node_id]
        execution = raw.get("execution") or {}
        config = dict(raw.get("config") or {})
        reads = {r for r in nodes_read_by(raw["type"], config) if r in by_id}
        body: ExecutionPlan | None = None
        if raw["type"] == FOR_EACH:
            body_nodes, body_edges = body_of(raw)
            plan_nodes, plan_edges = _plan_level(body_nodes, body_edges, by_id)
            body_ids = {n.id for n in plan_nodes}
            has_in = {e.target for e in plan_edges}
            has_out = {e.source for e in plan_edges}
            body = ExecutionPlan(
                nodes=plan_nodes,
                edges=plan_edges,
                entry_ids=[n.id for n in plan_nodes if n.id not in has_in],
                exit_ids=[n.id for n in plan_nodes if n.id not in has_out],
            )
            for inner in plan_nodes:  # what the body reads from outside of it
                reads |= {r for r in inner.reads if r not in body_ids}
            config.pop("body", None)
        ordered_reads = sorted(reads)
        nodes.append(
            PlanNode(
                id=node_id,
                type=raw["type"],
                config=config,
                reads=ordered_reads,
                port_types={
                    f"{read}.{port}": port_type
                    for read in ordered_reads
                    for port, port_type in (declared_ports(by_id[read]) or {}).items()
                },
                timeout_seconds=execution.get("timeout_seconds"),
                max_attempts=execution.get("max_attempts", 1),
                retry_backoff_seconds=execution.get("retry_backoff_seconds", 0),
                body=body,
            )
        )
    return nodes, edges


def build_plan(definition: Mapping[str, Any], trigger_type: str) -> ExecutionPlan:
    flat, _ = flatten(definition)
    by_id = {n["id"]: n for n in flat["nodes"]}
    nodes, edges = _plan_level(list(definition["nodes"]), list(definition.get("edges", [])), by_id)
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
