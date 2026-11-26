"""References (ADR-019): ``{{ nodes.<id>.output.<port>[.<field>...] }}`` and ``{{ item.<field> }}``.

A Reference is a pure path lookup. The grammar is fixed and tiny on purpose: References are the
route by which untrusted data reaches the arguments of side-effecting tools, so there are no
operators, calls, filters or computed indexes. ``payload`` is an alias for the trigger output.

``parse_reference`` is the single grammar used by this validator and, through the worker's
resolver, at run time, so what saves is exactly what runs.
"""

import re
from collections import deque
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from typing import Any

from workflow_schema.validation_report import IssueCode, Severity, ValidationIssue
from workflow_validation.context import ToolInfo, ValidationContext
from workflow_validation.rules import _edges, _issue, _nodes, _types_compatible, contains_reference

MAX_REFERENCE_DEPTH = 8  # path segments under `.output` (or under `payload` / `item`)
MAX_REFERENCE_LENGTH = 256  # characters of one `{{ ... }}`
MAX_REFERENCES_PER_NODE = 20
ALLOWED_ROOTS = ("nodes", "item", "payload")
__all__ = [
    "ReferenceSyntaxError",
    "check_references",
    "contains_reference",
    "declared_ports",
    "find_references",
    "parse_reference",
]

_PATH = re.compile(
    r"^\s*(?P<root>[A-Za-z_][A-Za-z0-9_]*)(?P<path>(?:\.[A-Za-z0-9_-]+|\[[0-9]+\])*)\s*$"
)
_SEGMENT = re.compile(r"\.([A-Za-z0-9_-]+)|\[([0-9]+)\]")
_NODE_ID_SEGMENT = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]*$")
_FIELD_SEGMENT = re.compile(r"^[a-z_][a-z0-9_]*$")

Segment = str | int  # a field name or a list index


@dataclass(frozen=True)
class ParsedReference:
    """A syntactically valid Reference. ``segments`` are the path below the root."""

    root: str
    segments: tuple[Segment, ...]


class ReferenceSyntaxError(ValueError):
    """The text between ``{{`` and ``}}`` is not a pure path."""


def parse_reference(inner: str) -> ParsedReference:
    """Parse the text between the braces. Anything that is not exactly ``root`` followed by
    ``.field`` / ``[index]`` segments is rejected; the root's validity is checked by the caller."""
    match = _PATH.match(inner)
    if match is None:
        raise ReferenceSyntaxError("a Reference is a plain path: no operators, calls or filters")
    segments: list[Segment] = [
        name if name else int(index) for name, index in _SEGMENT.findall(match["path"])
    ]
    return ParsedReference(root=match["root"], segments=tuple(segments))


def find_references(text: str) -> Iterator[tuple[str, str | None]]:
    """Every ``{{ ... }}`` in ``text`` as ``(raw_with_braces, inner)``; ``inner`` is ``None`` for a
    ``{{`` that is never closed."""
    position = 0
    while (start := text.find("{{", position)) != -1:
        end = text.find("}}", start + 2)
        if end == -1:
            yield text[start:], None
            return
        yield text[start : end + 2], text[start + 2 : end]
        position = end + 2


def _strings(value: Any) -> Iterator[str]:  # noqa: ANN401
    if isinstance(value, str):
        yield value
    elif isinstance(value, Mapping):
        if set(value) != {"expr"}:  # {"expr": ...} is the Expression language, not a Reference
            for item in value.values():
                yield from _strings(item)
    elif isinstance(value, list | tuple):
        for item in value:
            yield from _strings(item)


def _reference_fields(node: Mapping[str, Any]) -> dict[str, Any]:
    """The values of a node that may hold References: tool arguments and agent inputs only."""
    config = node.get("config")
    if not isinstance(config, Mapping):
        return {}
    key = {"action.tool": "arguments", "agent.run": "inputs"}.get(str(node.get("type")))
    values = config.get(key) if key else None
    return dict(values) if isinstance(values, Mapping) else {}


def _predecessors(definition: Mapping[str, Any], known: set[str]) -> dict[str, set[str]]:
    preds: dict[str, set[str]] = {node_id: set() for node_id in known}
    for edge in _edges(definition):
        source, target = edge.get("source"), edge.get("target")
        if isinstance(source, str) and isinstance(target, str) and {source, target} <= known:
            preds[target].add(source)
    return preds


def _ancestors(preds: Mapping[str, set[str]], node_id: str) -> set[str]:
    seen: set[str] = set()
    queue = deque(preds.get(node_id, ()))
    while queue:
        current = queue.popleft()
        if current in seen:
            continue
        seen.add(current)
        queue.extend(preds.get(current, ()))
    return seen


def _reachable_avoiding(
    entries: set[str], successors: Mapping[str, set[str]], avoid: str, goal: str
) -> bool:
    """Whether some path from an entry trigger to ``goal`` does not pass through ``avoid``."""
    seen: set[str] = set()
    queue = deque(e for e in entries if e != avoid)
    while queue:
        current = queue.popleft()
        if current == goal:
            return True
        if current in seen:
            continue
        seen.add(current)
        queue.extend(s for s in successors.get(current, ()) if s != avoid)
    return False


class _Graph:
    """The structural facts the Reference rules need, computed once per definition."""

    def __init__(self, definition: Mapping[str, Any]) -> None:
        self.by_id = {n["id"]: n for n in _nodes(definition) if isinstance(n.get("id"), str)}
        known = set(self.by_id)
        self.preds = _predecessors(definition, known)
        self.succs: dict[str, set[str]] = {node_id: set() for node_id in known}
        for target, sources in self.preds.items():
            for source in sources:
                self.succs[source].add(target)
        self.triggers = {
            i for i, n in self.by_id.items() if str(n.get("type")).startswith("trigger.")
        }
        self.branches = {i for i, n in self.by_id.items() if n.get("type") == "condition.branch"}

    def always_executes(self, source: str, consumer: str) -> str | None:
        """None when ``source`` certainly ran before ``consumer``, else why it may not have."""
        if source == consumer or source not in _ancestors(self.preds, consumer):
            return "is not upstream of this node"
        if source in self.triggers and len(self.triggers) > 1:
            return "is one of several triggers; use payload for the trigger output"
        if not _reachable_avoiding(self.triggers, self.succs, source, consumer):
            return None  # every path to the consumer passes through the source
        if self.branches & _ancestors(self.preds, consumer):
            return "may be skipped: it is not on every path to this node after a Branch"
        return None


def declared_ports(node: Mapping[str, Any]) -> dict[str, str] | None:
    """Named output ports with their types, or ``None`` when the node's outputs are open (not
    declared, empty, or only the uniform ``payload`` port, which carries free-form data). The
    ``output`` node is the exception: it produces nothing, so nothing can be referenced."""
    if node.get("type") == "output":
        return {}
    raw = node.get("outputs")
    if not isinstance(raw, list):
        return None
    ports = {
        p["name"]: str(p.get("type"))
        for p in raw
        if isinstance(p, Mapping) and isinstance(p.get("name"), str)
    }
    return None if not ports or set(ports) == {"payload"} else ports


def _expected_type(tool: ToolInfo | None, argument: str) -> str | None:
    if tool is None:
        return None
    properties = tool.input_schema.get("properties")
    prop = properties.get(argument) if isinstance(properties, Mapping) else None
    declared = prop.get("type") if isinstance(prop, Mapping) else None
    return declared if isinstance(declared, str) else None


def check_references(
    definition: Mapping[str, Any],
    context: ValidationContext,
    *,
    for_each_body: frozenset[str] = frozenset(),
) -> list[ValidationIssue]:
    """ADR-019 save-time rules for References in ``action.tool.arguments``/``agent.run.inputs``.

    ``for_each_body`` is the extension point for ADR-024: ids of nodes that sit inside a For-Each
    body, where ``item`` is allowed. No node type creates a body yet, so it is empty.
    """
    graph = _Graph(definition)
    tools = {t.name: t for t in context.tools}
    issues: list[ValidationIssue] = []
    for node_id, node in graph.by_id.items():
        fields = _reference_fields(node)
        config = node.get("config")
        tool = tools.get(str(config.get("tool"))) if isinstance(config, Mapping) else None
        count = 0
        for argument, value in fields.items():
            for text in _strings(value):
                for raw, inner in find_references(text):
                    count += 1
                    issues.extend(
                        _check_one(
                            graph,
                            node_id,
                            raw,
                            inner,
                            whole_value=isinstance(value, str) and value.strip() == raw,
                            expected=_expected_type(tool, argument)
                            if node.get("type") == "action.tool"
                            else None,
                            in_for_each=node_id in for_each_body,
                        )
                    )
        if count > MAX_REFERENCES_PER_NODE:
            issues.append(
                _issue(
                    IssueCode.REFERENCE_LIMIT_EXCEEDED,
                    Severity.ERROR,
                    f"Node {node_id!r} has {count} References; the limit is "
                    f"{MAX_REFERENCES_PER_NODE}.",
                    "Reduce the number of References, for example by merging data upstream.",
                    node_id=node_id,
                )
            )
    return issues


def _check_one(  # noqa: PLR0911
    graph: _Graph,
    node_id: str,
    raw: str,
    inner: str | None,
    *,
    whole_value: bool,
    expected: str | None,
    in_for_each: bool,
) -> list[ValidationIssue]:
    shown = raw if len(raw) <= 60 else raw[:57] + "..."

    def fail(code: IssueCode, message: str, resolution: str) -> list[ValidationIssue]:
        return [_issue(code, Severity.ERROR, f"Node {node_id!r}: {message}", resolution, node_id)]

    if len(raw) > MAX_REFERENCE_LENGTH:
        return fail(
            IssueCode.REFERENCE_LIMIT_EXCEEDED,
            f"Reference {shown!r} is longer than {MAX_REFERENCE_LENGTH} characters.",
            "Use a shorter path.",
        )
    not_pure = "Use a plain path such as {{ nodes.<id>.output.<port>.<field> }}."
    if inner is None:
        return fail(IssueCode.REFERENCE_NOT_PURE, f"Reference {shown!r} is never closed.", not_pure)
    try:
        parsed = parse_reference(inner)
    except ReferenceSyntaxError as exc:
        return fail(IssueCode.REFERENCE_NOT_PURE, f"Reference {shown!r}: {exc}.", not_pure)
    if parsed.root not in ALLOWED_ROOTS:
        return fail(
            IssueCode.UNKNOWN_REFERENCE_ROOT,
            f"Reference {shown!r} starts with {parsed.root!r}.",
            "Start References with nodes, item or payload.",
        )
    if parsed.root == "item":
        if in_for_each:
            return _check_depth(node_id, shown, parsed.segments)
        return fail(
            IssueCode.ITEM_OUTSIDE_FOR_EACH,
            f"Reference {shown!r} uses item outside a For-Each body.",
            "Use item only inside a For-Each body, or reference a node with nodes.<id>.output.",
        )
    if parsed.root == "payload":
        return _check_depth(node_id, shown, parsed.segments) or _check_fields(
            node_id, shown, parsed.segments
        )
    return _check_node_reference(graph, node_id, shown, parsed, whole_value, expected)


def _check_depth(
    node_id: str, shown: str, below_output: tuple[Segment, ...]
) -> list[ValidationIssue]:
    if len(below_output) > MAX_REFERENCE_DEPTH:
        return [
            _issue(
                IssueCode.REFERENCE_TOO_DEEP,
                Severity.ERROR,
                f"Node {node_id!r}: Reference {shown!r} is deeper than {MAX_REFERENCE_DEPTH} "
                "segments.",
                "Reference a shallower field and reshape the data upstream.",
                node_id,
            )
        ]
    return []


def _check_fields(node_id: str, shown: str, segments: tuple[Segment, ...]) -> list[ValidationIssue]:
    bad = [s for s in segments if isinstance(s, str) and not _FIELD_SEGMENT.match(s)]
    if not bad:
        return []
    return [
        _issue(
            IssueCode.REFERENCE_NOT_PURE,
            Severity.ERROR,
            f"Node {node_id!r}: Reference {shown!r} has a segment that is not a field name "
            "(lowercase letters, digits and underscores).",
            "Use plain lowercase field names.",
            node_id,
        )
    ]


def _check_node_reference(  # noqa: PLR0911
    graph: _Graph,
    node_id: str,
    shown: str,
    parsed: ParsedReference,
    whole_value: bool,
    expected: str | None,
) -> list[ValidationIssue]:
    def fail(code: IssueCode, message: str, resolution: str) -> list[ValidationIssue]:
        return [_issue(code, Severity.ERROR, f"Node {node_id!r}: {message}", resolution, node_id)]

    segments = parsed.segments
    target = segments[0] if segments and isinstance(segments[0], str) else None
    if target is None or not _NODE_ID_SEGMENT.match(target) or target not in graph.by_id:
        return fail(
            IssueCode.REFERENCE_UNKNOWN_NODE,
            f"Reference {shown!r} names a node that does not exist.",
            "Reference an existing upstream node by its id.",
        )
    if len(segments) < 3 or segments[1] != "output" or not isinstance(segments[2], str):
        return fail(
            IssueCode.REFERENCE_UNKNOWN_PORT,
            f"Reference {shown!r} must have the form nodes.<id>.output.<port>.",
            "Name an output port of the node.",
        )
    below = segments[2:]
    problems = _check_depth(node_id, shown, below) or _check_fields(node_id, shown, below)
    if problems:
        return problems
    reason = graph.always_executes(target, node_id)
    if reason is not None:
        return fail(
            IssueCode.REFERENCE_FORWARD,
            f"Reference {shown!r}: node {target!r} {reason}.",
            "Reference a node that always runs before this one, or connect it upstream.",
        )
    ports = declared_ports(graph.by_id[target])
    port = str(segments[2])
    if ports is None:
        return []  # open outputs (free-form payload): nothing more can be checked statically
    if port not in ports:
        return fail(
            IssueCode.REFERENCE_UNKNOWN_PORT,
            f"Reference {shown!r}: node {target!r} has no output port {port!r}.",
            f"Use one of its ports: {', '.join(sorted(ports)) or '(none)'}.",
        )
    if whole_value and len(below) == 1 and expected is not None:
        produced = ports[port]
        if not _types_compatible(produced, expected):
            return fail(
                IssueCode.REFERENCE_TYPE_MISMATCH,
                f"Reference {shown!r} produces {produced} but the argument expects {expected}.",
                "Reference a port of the right type or reshape the data with a transform node.",
            )
    return []
