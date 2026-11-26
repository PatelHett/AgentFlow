"""ADR-024 rules: Branch cases, Join policies and For-Each bodies.

A For-Each body is a sub-graph stored inside the Node. ``flatten`` turns a definition into one
flat view (top-level nodes plus every body node, the body edges, and synthetic edges that carry
data into the body entry and out of the body exit) so the existing node, tool, separation and
Reference rules also cover body nodes; cycles, structure and nesting are checked per level here.
"""

from collections import deque
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from typing import Any

from workflow_schema.models import (
    MAX_BODY_NODES,
    MAX_BRANCH_CASES,
    MAX_FOR_EACH_CONCURRENCY,
    MAX_FOR_EACH_ITEMS,
)
from workflow_schema.validation_report import IssueCode, Severity, ValidationIssue
from workflow_validation.references import (
    ReferenceSyntaxError,
    declared_ports,
    find_references,
    parse_reference,
)
from workflow_validation.rules import _edges, _issue, _nodes, _str_id, check_cycles

MAX_NESTING = 2
MAX_JOIN_INPUTS = 20
MAX_FAN_OUT = 10
FOR_EACH = "control.for_each"
JOIN = "control.join"
BRANCH = "condition.branch"
ELSE = "else"


def body_of(node: Mapping[str, Any]) -> tuple[list[Mapping[str, Any]], list[Mapping[str, Any]]]:
    """The raw body nodes and edges of a For-Each node (empty when malformed)."""
    config = node.get("config")
    body = config.get("body") if isinstance(config, Mapping) else None
    if not isinstance(body, Mapping):
        return [], []
    nodes, edges = body.get("nodes"), body.get("edges")
    return (
        [n for n in nodes if isinstance(n, Mapping)] if isinstance(nodes, list) else [],
        [e for e in edges if isinstance(e, Mapping)] if isinstance(edges, list) else [],
    )


def _entries_and_exits(
    nodes: list[Mapping[str, Any]], edges: list[Mapping[str, Any]]
) -> tuple[list[str], list[str]]:
    ids = [i for i in (_str_id(n) for n in nodes) if i is not None]
    targets = {e.get("target") for e in edges}
    sources = {e.get("source") for e in edges}
    return [i for i in ids if i not in targets], [i for i in ids if i not in sources]


@dataclass(frozen=True)
class Level:
    """One graph level: the top-level graph or one For-Each body."""

    nodes: list[Mapping[str, Any]]
    edges: list[Mapping[str, Any]]
    depth: int  # number of For-Each bodies around this level
    owner: str | None  # id of the For-Each whose body this is


def levels(definition: Mapping[str, Any]) -> Iterator[Level]:
    stack = [Level(_nodes(definition), _edges(definition), 0, None)]
    while stack:
        level = stack.pop(0)
        yield level
        for node in level.nodes:
            if node.get("type") == FOR_EACH:
                nodes, edges = body_of(node)
                stack.append(Level(nodes, edges, level.depth + 1, _str_id(node)))


def flatten(definition: Mapping[str, Any]) -> tuple[dict[str, Any], frozenset[str]]:
    """``(flat definition, ids of all nodes inside a For-Each body)``. Without a For-Each the
    definition is returned unchanged."""
    if not any(n.get("type") == FOR_EACH for n in _nodes(definition)) and not any(
        n.get("type") == FOR_EACH for lvl in levels(definition) for n in lvl.nodes
    ):
        return dict(definition), frozenset()
    nodes: list[Mapping[str, Any]] = []
    edges: list[Mapping[str, Any]] = []
    body_ids: set[str] = set()

    def add(
        level_nodes: list[Mapping[str, Any]], level_edges: list[Mapping[str, Any]], inside: bool
    ) -> None:
        nodes.extend(level_nodes)
        edges.extend(level_edges)
        if inside:
            body_ids.update(i for i in (_str_id(n) for n in level_nodes) if i is not None)
        for node in level_nodes:
            if node.get("type") != FOR_EACH:
                continue
            body_nodes, body_edges = body_of(node)
            owner = str(_str_id(node))
            entries, exits = _entries_and_exits(body_nodes, body_edges)
            for entry in entries:
                edges.append({"id": f"__enter_{owner}_{entry}", "source": owner, "target": entry})
            for edge in level_edges:
                if edge.get("source") == owner:
                    for out in exits:
                        edges.append(
                            {
                                "id": f"__exit_{edge.get('id')}_{out}",
                                "source": out,
                                "target": edge.get("target"),
                            }
                        )
            add(body_nodes, body_edges, True)

    add(_nodes(definition), _edges(definition), False)
    return {**definition, "nodes": nodes, "edges": edges}, frozenset(body_ids)


def _ancestors_or_self(preds: Mapping[str, set[str]], node_id: str) -> set[str]:
    seen = {node_id}
    queue = deque([node_id])
    while queue:
        for p in preds.get(queue.popleft(), ()):
            if p not in seen:
                seen.add(p)
                queue.append(p)
    return seen


def check_control_flow(definition: Mapping[str, Any]) -> list[ValidationIssue]:
    issues: list[ValidationIssue] = []
    body_node_ids = {
        i
        for lvl in levels(definition)
        if lvl.owner is not None
        for i in (_str_id(n) for n in lvl.nodes)
        if i is not None
    }
    for edge in _edges(definition):  # a top-level edge may not reach into a body
        if edge.get("source") in body_node_ids or edge.get("target") in body_node_ids:
            issues.append(
                _issue(
                    IssueCode.FOR_EACH_BODY_INVALID,
                    Severity.ERROR,
                    f"Edge {edge.get('id')!r} crosses a For-Each body boundary.",
                    "Connect to the For-Each node itself; data enters the body through item "
                    "and upstream References.",
                    edge_id=str(edge.get("id")),
                )
            )
    for lvl in levels(definition):
        issues.extend(_check_level(lvl, definition))
        if lvl.owner is not None:
            issues.extend(check_cycles({"nodes": lvl.nodes, "edges": lvl.edges}))
    return issues


def _check_level(lvl: Level, definition: Mapping[str, Any]) -> list[ValidationIssue]:
    issues: list[ValidationIssue] = []
    by_id = {i: n for n in lvl.nodes if (i := _str_id(n)) is not None}
    preds: dict[str, set[str]] = {i: set() for i in by_id}
    out_edges: dict[str, list[Mapping[str, Any]]] = {i: [] for i in by_id}
    in_edges: dict[str, list[Mapping[str, Any]]] = {i: [] for i in by_id}
    for e in lvl.edges:
        s, t = e.get("source"), e.get("target")
        if isinstance(s, str) and isinstance(t, str) and s in by_id and t in by_id:
            preds[t].add(s)
            out_edges[s].append(e)
            in_edges[t].append(e)
    if lvl.owner is not None:
        issues.extend(_check_body(lvl, by_id, preds))
    cyclic = bool(check_cycles({"nodes": lvl.nodes, "edges": lvl.edges}))  # reported elsewhere
    for node_id, node in by_id.items():
        kind = node.get("type")
        if kind == BRANCH:
            issues.extend(_check_branch(node_id, node, out_edges[node_id]))
        elif kind == JOIN:
            issues.extend(_check_join(node_id, node, in_edges[node_id], preds, by_id))
        elif kind == FOR_EACH:
            issues.extend(_check_for_each(node_id, node, lvl.depth + 1, definition))
        if kind != BRANCH and len(out_edges[node_id]) > MAX_FAN_OUT:
            issues.append(
                _issue(
                    IssueCode.FANOUT_TOO_WIDE,
                    Severity.ERROR,
                    f"Node {node_id!r} fans out to {len(out_edges[node_id])} nodes; the limit "
                    f"is {MAX_FAN_OUT}.",
                    "Reduce the fan-out, for example with a For-Each.",
                    node_id=node_id,
                )
            )
        if cyclic:
            continue  # ancestor reasoning is meaningless in a cycle
        if kind not in (JOIN, "output") and len(in_edges[node_id]) > 1:
            issues.extend(_check_convergence(node_id, in_edges[node_id], preds, by_id))
        if (
            kind == "output"
            and len(in_edges[node_id]) > 1
            and _fans_out(in_edges[node_id], preds, by_id)
        ):
            issues.append(
                _issue(
                    IssueCode.IMPLICIT_JOIN,
                    Severity.WARNING,
                    f"Output node {node_id!r} joins parallel paths implicitly (policy all).",
                    "Add a Join node to make the policy visible.",
                    node_id=node_id,
                )
            )
    return issues


def _fan_out_ancestor(
    sources: list[str],
    preds: Mapping[str, set[str]],
    by_id: Mapping[str, Mapping[str, Any]],
    *,
    include_branches: bool = False,
) -> bool:
    common: set[str] | None = None
    for s in sources:
        anc = _ancestors_or_self(preds, s)
        common = anc if common is None else common & anc
    succ_count: dict[str, int] = {}
    for targets in preds.values():
        for p in targets:
            succ_count[p] = succ_count.get(p, 0) + 1
    return any(
        succ_count.get(c, 0) > 1 and (include_branches or by_id[c].get("type") != BRANCH)
        for c in (common or set())
        if c in by_id
    )


def _fans_out(
    in_edges: list[Mapping[str, Any]],
    preds: Mapping[str, set[str]],
    by_id: Mapping[str, Mapping[str, Any]],
) -> bool:
    sources = sorted({str(e.get("source")) for e in in_edges})
    return len(sources) > 1 and _fan_out_ancestor(sources, preds, by_id)


def _check_convergence(
    node_id: str,
    in_edges: list[Mapping[str, Any]],
    preds: Mapping[str, set[str]],
    by_id: Mapping[str, Mapping[str, Any]],
) -> list[ValidationIssue]:
    if not _fans_out(in_edges, preds, by_id):
        return []
    return [
        _issue(
            IssueCode.JOIN_REQUIRED,
            Severity.ERROR,
            f"Node {node_id!r} receives parallel paths of a fan-out without a Join.",
            "Insert a control.join node (policy all, any or optional) before this node.",
            node_id=node_id,
        )
    ]


def _check_branch(
    node_id: str, node: Mapping[str, Any], out: list[Mapping[str, Any]]
) -> list[ValidationIssue]:
    config = node.get("config")
    cases = config.get("cases") if isinstance(config, Mapping) else None
    if not isinstance(cases, list):
        return []  # the two-way form: handles true/false, checked by the edge rules
    issues: list[ValidationIssue] = []
    names = [c.get("name") for c in cases if isinstance(c, Mapping)]
    seen: set[Any] = set()
    for name in names:
        if name in seen or name == ELSE:
            issues.append(
                _issue(
                    IssueCode.BRANCH_DUPLICATE_CASE,
                    Severity.ERROR,
                    f"Branch {node_id!r} has a duplicate or reserved case name {name!r}.",
                    "Give every case a unique name other than 'else'.",
                    node_id=node_id,
                )
            )
        seen.add(name)
    if len(cases) > MAX_BRANCH_CASES:
        return issues  # reported as an invalid config
    allowed = {*names, ELSE}
    for e in out:
        if e.get("source_handle") not in allowed:
            issues.append(
                _issue(
                    IssueCode.BRANCH_HANDLE_UNKNOWN,
                    Severity.ERROR,
                    f"Edge {e.get('id')!r} leaves Branch {node_id!r} through handle "
                    f"{e.get('source_handle')!r}, which is not a case or 'else'.",
                    "Use a case name or 'else' as the source handle.",
                    node_id=node_id,
                    edge_id=str(e.get("id")),
                )
            )
    if not any(e.get("source_handle") == ELSE for e in out):
        issues.append(
            _issue(
                IssueCode.BRANCH_MISSING_ELSE,
                Severity.ERROR,
                f"Branch {node_id!r} has no edge for 'else'.",
                "Connect the 'else' handle to the path taken when no case matches.",
                node_id=node_id,
            )
        )
    return issues


def _check_join(
    node_id: str,
    node: Mapping[str, Any],
    incoming: list[Mapping[str, Any]],
    preds: Mapping[str, set[str]],
    by_id: Mapping[str, Mapping[str, Any]],
) -> list[ValidationIssue]:
    issues: list[ValidationIssue] = []
    config = node.get("config")
    policy = config.get("policy", "all") if isinstance(config, Mapping) else "all"
    if policy not in ("all", "any", "optional"):
        issues.append(
            _issue(
                IssueCode.JOIN_INVALID_POLICY,
                Severity.ERROR,
                f"Join {node_id!r} has unknown policy {policy!r}.",
                "Use policy all, any or optional.",
                node_id=node_id,
            )
        )
    if len(incoming) < 2:
        issues.append(
            _issue(
                IssueCode.JOIN_TOO_FEW_INPUTS,
                Severity.ERROR,
                f"Join {node_id!r} has {len(incoming)} incoming edge(s); it needs at least 2.",
                "Connect at least two paths to the Join, or remove it.",
                node_id=node_id,
            )
        )
        return issues
    if len(incoming) > MAX_JOIN_INPUTS:
        issues.append(
            _issue(
                IssueCode.JOIN_TOO_MANY_INPUTS,
                Severity.ERROR,
                f"Join {node_id!r} has {len(incoming)} incoming edges; the limit is "
                f"{MAX_JOIN_INPUTS}.",
                "Merge paths in stages.",
                node_id=node_id,
            )
        )
    sources = sorted({str(e.get("source")) for e in incoming})
    if len(sources) > 1 and not _fan_out_ancestor(
        sources, preds, by_id, include_branches=policy == "any"
    ):
        issues.append(
            _issue(
                IssueCode.JOIN_WITHOUT_FANOUT,
                Severity.ERROR,
                f"The paths into Join {node_id!r} do not share a common fan-out ancestor.",
                "Fan out from one node into the paths, then join them.",
                node_id=node_id,
            )
        )
    return issues


def _single_reference(text: Any) -> str | None:  # noqa: ANN401
    """The inner text when ``text`` is exactly one ``{{ ... }}`` Reference."""
    if not isinstance(text, str):
        return None
    found = list(find_references(text))
    if len(found) != 1 or found[0][1] is None or text.strip() != found[0][0]:
        return None
    return found[0][1]


def _check_for_each(
    node_id: str, node: Mapping[str, Any], depth: int, definition: Mapping[str, Any]
) -> list[ValidationIssue]:
    issues: list[ValidationIssue] = []
    config = node.get("config")
    config = config if isinstance(config, Mapping) else {}

    def bad(code: IssueCode, message: str, resolution: str) -> None:
        issues.append(_issue(code, Severity.ERROR, message, resolution, node_id=node_id))

    max_items = config.get("max_items")
    if "max_items" in config and (
        isinstance(max_items, bool)
        or not isinstance(max_items, int)
        or not 1 <= max_items <= MAX_FOR_EACH_ITEMS
    ):
        bad(
            IssueCode.FOR_EACH_UNBOUNDED,
            f"For-Each {node_id!r} max_items must be an integer from 1 to {MAX_FOR_EACH_ITEMS}.",
            f"Set max_items to at most {MAX_FOR_EACH_ITEMS}.",
        )
    concurrency = config.get("concurrency")
    if (
        isinstance(concurrency, int)
        and not isinstance(concurrency, bool)
        and (concurrency > MAX_FOR_EACH_CONCURRENCY)
    ):
        bad(
            IssueCode.FOR_EACH_CONCURRENCY_TOO_HIGH,
            f"For-Each {node_id!r} concurrency {concurrency} is over the limit "
            f"{MAX_FOR_EACH_CONCURRENCY}.",
            f"Use a concurrency of at most {MAX_FOR_EACH_CONCURRENCY}.",
        )
    inner = _single_reference(config.get("items"))
    parsed = None
    if inner is not None:
        try:
            parsed = parse_reference(inner)
        except ReferenceSyntaxError:
            parsed = None
    if parsed is None or parsed.root not in ("nodes", "payload", "item"):
        bad(
            IssueCode.FOR_EACH_UNBOUNDED,
            f"For-Each {node_id!r} items must be one Reference to a list.",
            "Set items to a Reference such as {{ nodes.<id>.output.<port> }}.",
        )
    elif parsed.root == "nodes" and len(parsed.segments) == 3:
        flat_nodes = {i: n for lvl in levels(definition) for n in lvl.nodes if (i := _str_id(n))}
        source = flat_nodes.get(str(parsed.segments[0]))
        ports = declared_ports(source) if source is not None else None
        port_type = (ports or {}).get(str(parsed.segments[2]))
        if port_type is not None and port_type not in ("array", "any"):
            bad(
                IssueCode.FOR_EACH_UNBOUNDED,
                f"For-Each {node_id!r} items refer to a {port_type}, not a list.",
                "Reference a port of type array.",
            )
    if depth > MAX_NESTING:
        bad(
            IssueCode.NESTING_TOO_DEEP,
            f"For-Each {node_id!r} is nested {depth} deep; the limit is {MAX_NESTING}.",
            "Flatten the loops or split the work into separate Workflows.",
        )
    return issues


def _check_body(
    lvl: Level, by_id: Mapping[str, Mapping[str, Any]], preds: Mapping[str, set[str]]
) -> list[ValidationIssue]:
    owner = str(lvl.owner)
    issues: list[ValidationIssue] = []

    def bad(message: str, resolution: str) -> None:
        issues.append(
            _issue(IssueCode.FOR_EACH_BODY_INVALID, Severity.ERROR, message, resolution, owner)
        )

    entries, exits = _entries_and_exits(lvl.nodes, lvl.edges)
    if len(entries) != 1 or len(exits) != 1:
        bad(
            f"The body of For-Each {owner!r} must have exactly one entry and one exit "
            f"(found {len(entries)} and {len(exits)}).",
            "Shape the body as one chain or one sub-graph with a single start and end node.",
        )
    if len(lvl.nodes) > MAX_BODY_NODES:
        bad(
            f"The body of For-Each {owner!r} has {len(lvl.nodes)} nodes; the limit is "
            f"{MAX_BODY_NODES}.",
            "Move work into another Workflow or reduce the body.",
        )
    for node_id, node in by_id.items():
        kind = str(node.get("type"))
        if kind.startswith("trigger.") or kind == "output":
            bad(
                f"The body of For-Each {owner!r} contains {kind} node {node_id!r}.",
                "Triggers and output nodes belong outside a For-Each body.",
            )
    for e in lvl.edges:
        if e.get("source") not in by_id or e.get("target") not in by_id:
            bad(
                f"Edge {e.get('id')!r} in the body of For-Each {owner!r} leaves the body.",
                "Body edges connect body nodes only; use item and upstream References.",
            )
    return issues
