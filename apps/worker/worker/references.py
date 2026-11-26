"""Run-time resolution of References (ADR-019).

A Reference is a pure path lookup. It is resolved here, by the backend, with the same grammar the
validator used at save time (``workflow_validation.references``); no model and no expression
engine ever sees it. A missing path never becomes ``null`` or an empty string: the step fails with
``ReferenceUnresolved``. Error messages name the Reference and the missing segment, never a value.
"""

import ast
import json
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from agentflow_execution import ErrorType
from worker.errors import NodeExecutionError
from workflow_validation.references import (
    ReferenceSyntaxError,
    find_references,
    parse_reference,
)

MAX_RESOLVED_BYTES = 256 * 1024  # one resolved argument (ADR-019 limits)
_MISSING = object()


@dataclass(frozen=True)
class ReferenceScope:
    """Everything a Reference may read. ``nodes`` holds the outputs of the referenced nodes."""

    trigger_input: Mapping[str, Any]
    nodes: Mapping[str, Mapping[str, Any]] = field(default_factory=dict)
    port_types: Mapping[str, str] = field(default_factory=dict)  # "<node>.<port>" -> data type
    item: Any = _MISSING  # the current For-Each element (ADR-024); absent outside a body


def _fail(error: ErrorType, message: str) -> NodeExecutionError:
    return NodeExecutionError(error, message)  # not retryable: another attempt would repeat it


def _matches(value: Any, data_type: str) -> bool:  # noqa: ANN401, PLR0911
    match data_type:
        case "string":
            return isinstance(value, str)
        case "boolean":
            return isinstance(value, bool)
        case "integer":
            return isinstance(value, int) and not isinstance(value, bool)
        case "number":
            return isinstance(value, int | float) and not isinstance(value, bool)
        case "object":
            return isinstance(value, Mapping)
        case "array":
            return isinstance(value, list | tuple)
        case _:
            return True  # any


def _walk(raw: str, value: Any, segments: tuple[str | int, ...]) -> Any:  # noqa: ANN401
    for segment in segments:
        if isinstance(segment, int):
            if not isinstance(value, list | tuple) or segment >= len(value):
                raise _fail(
                    ErrorType.REFERENCE_UNRESOLVED,
                    f"Reference {raw} could not be resolved: index {segment} does not exist.",
                )
            value = value[segment]
        else:
            if not isinstance(value, Mapping) or segment not in value:
                raise _fail(
                    ErrorType.REFERENCE_UNRESOLVED,
                    f"Reference {raw} could not be resolved: segment {segment!r} is missing.",
                )
            value = value[segment]
    if value is None:
        raise _fail(
            ErrorType.REFERENCE_UNRESOLVED,
            f"Reference {raw} could not be resolved: the value is null.",
        )
    return value


def resolve_reference(raw: str, inner: str, scope: ReferenceScope) -> Any:  # noqa: ANN401
    try:
        parsed = parse_reference(inner)
    except ReferenceSyntaxError:
        raise _fail(ErrorType.REFERENCE_UNRESOLVED, f"{raw} is not a valid Reference.") from None
    segments = parsed.segments
    match parsed.root:
        case "payload":
            return _walk(raw, scope.trigger_input, segments)
        case "item":
            if scope.item is _MISSING:
                raise _fail(
                    ErrorType.REFERENCE_UNRESOLVED, f"Reference {raw} used outside a For-Each body."
                )
            return _walk(raw, scope.item, segments)
        case "nodes":
            if len(segments) < 3 or segments[1] != "output" or not isinstance(segments[0], str):
                raise _fail(ErrorType.REFERENCE_UNRESOLVED, f"{raw} is not a valid Reference.")
            node_id, port = segments[0], segments[2]
            if node_id not in scope.nodes:
                raise _fail(
                    ErrorType.REFERENCE_UNRESOLVED,
                    f"Reference {raw} could not be resolved: node {node_id!r} has no output.",
                )
            value = _walk(raw, scope.nodes[node_id], segments[2:])
            declared = scope.port_types.get(f"{node_id}.{port}")
            if len(segments) == 3 and declared is not None and not _matches(value, declared):
                raise _fail(
                    ErrorType.REFERENCE_TYPE_ERROR,
                    f"Reference {raw} produced {_type_name(value)}, "
                    f"but port {port!r} is {declared}.",
                )
            return value
        case _:
            raise _fail(ErrorType.REFERENCE_UNRESOLVED, f"{raw} is not a valid Reference.")


def _type_name(value: Any) -> str:  # noqa: ANN401
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, int):
        return "integer"
    if isinstance(value, float):
        return "number"
    if isinstance(value, str):
        return "string"
    if isinstance(value, Mapping):
        return "object"
    return "array" if isinstance(value, list | tuple) else type(value).__name__


def _as_text(value: Any) -> str:  # noqa: ANN401
    if isinstance(value, str):
        return value
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int | float):
        return str(value)
    return json.dumps(value, ensure_ascii=False, default=str)


def _size(value: Any) -> int:  # noqa: ANN401
    return len(json.dumps(value, ensure_ascii=False, default=str).encode())


def _resolve_string(text: str, scope: ReferenceScope) -> Any:  # noqa: ANN401
    found = list(find_references(text))
    if not found:
        return text
    if len(found) == 1 and text.strip() == found[0][0]:
        raw, inner = found[0]
        return resolve_reference(raw, inner or "", scope)  # whole value: the typed value itself
    pieces: list[str] = []
    rest = text
    for raw, inner in found:
        head, _, rest = rest.partition(raw)
        pieces.extend((head, _as_text(resolve_reference(raw, inner or "", scope))))
    pieces.append(rest)
    return "".join(pieces)


def resolve_references(value: Any, scope: ReferenceScope) -> Any:  # noqa: ANN401
    """Resolve every Reference inside ``value`` (strings, nested in lists and objects)."""
    if isinstance(value, str):
        return _resolve_string(value, scope)
    if isinstance(value, list):
        return [resolve_references(v, scope) for v in value]
    if isinstance(value, dict):
        return {k: resolve_references(v, scope) for k, v in value.items()}
    return value


def resolve_argument(name: str, value: Any, scope: ReferenceScope) -> Any:  # noqa: ANN401
    """One argument or agent input, with the size cap applied to the resolved value."""
    resolved = resolve_references(value, scope)
    if resolved is not value and (size := _size(resolved)) > MAX_RESOLVED_BYTES:
        raise _fail(
            ErrorType.REFERENCE_VALUE_TOO_LARGE,
            f"Argument {name!r} resolved to {size} bytes; the limit is {MAX_RESOLVED_BYTES}.",
        )
    return resolved


# --- static analysis for the planner (which node outputs does a node read?) ---------------------


def _reference_nodes(value: Any) -> set[str]:  # noqa: ANN401
    if isinstance(value, str):
        found: set[str] = set()
        for _, inner in find_references(value):
            try:
                parsed = parse_reference(inner or "")
            except ReferenceSyntaxError:
                continue
            if parsed.root == "nodes" and parsed.segments and isinstance(parsed.segments[0], str):
                found.add(parsed.segments[0])
        return found
    if isinstance(value, Mapping):
        return set().union(*(_reference_nodes(v) for v in value.values())) if value else set()
    if isinstance(value, list | tuple):
        return set().union(*(_reference_nodes(v) for v in value)) if value else set()
    return set()


def _expression_nodes(expression: str) -> set[str]:
    """Node ids named statically in an expression: ``nodes.<id>`` or ``nodes['<id>']``."""
    try:
        tree = ast.parse(expression.strip(), mode="eval")
    except (SyntaxError, ValueError, RecursionError, MemoryError):
        return set()
    found: set[str] = set()
    for sub in ast.walk(tree):
        if isinstance(sub, ast.Attribute) and isinstance(sub.value, ast.Name):
            if sub.value.id == "nodes":
                found.add(sub.attr)
        elif (
            isinstance(sub, ast.Subscript)
            and isinstance(sub.value, ast.Name)
            and sub.value.id == "nodes"
            and isinstance(sub.slice, ast.Constant)
            and isinstance(sub.slice.value, str)
        ):
            found.add(sub.slice.value)
    return found


def nodes_read_by(node_type: str, config: Mapping[str, Any]) -> list[str]:
    """Ids of the nodes whose outputs this node reads through ``nodes.<id>`` (sorted)."""
    if node_type == "action.tool":
        found = _reference_nodes(config.get("arguments") or {})
        arguments = config.get("arguments")
        if isinstance(arguments, Mapping):
            for value in arguments.values():
                if isinstance(value, Mapping) and set(value) == {"expr"}:
                    expr = value["expr"]
                    found |= _expression_nodes(expr) if isinstance(expr, str) else set()
        return sorted(found)
    if node_type == "agent.run":
        return sorted(_reference_nodes(config.get("inputs") or {}))
    if node_type in ("action.transform", "condition.branch"):
        expression = config.get("expression")
        found = _expression_nodes(expression) if isinstance(expression, str) else set()
        cases = config.get("cases")  # ADR-024: a Branch with cases
        for case in cases if isinstance(cases, list) else []:
            if isinstance(case, Mapping) and isinstance(case.get("expression"), str):
                found |= _expression_nodes(case["expression"])
        return sorted(found)
    if node_type == "control.for_each":  # the body's own reads are added by the planner
        return sorted(_reference_nodes(config.get("items") or ""))
    return []
