"""A deliberately small, safe expression evaluator for transform and condition nodes.

Expressions are parsed with ``ast`` and walked against a whitelist: no attribute access to
Python objects, no calls except a few pure builtins, no comprehensions, lambdas, imports or
power operator. ``a.b`` is a key lookup on mappings, never a Python attribute. User-supplied
expressions therefore cannot reach the file system, network or interpreter internals.
"""

import ast
import operator
from collections.abc import Callable, Mapping
from typing import Any

MAX_EXPRESSION_LENGTH = 1000
MAX_EXPRESSION_DEPTH = 40  # nesting of the parsed tree; the evaluator recurses this deep at most
MAX_RESULT_SIZE = 1_000_000  # longest string or list any step of an expression may produce


class ExpressionError(Exception):
    """The expression is malformed, uses a forbidden construct, or failed to evaluate."""


def _guard_size(size: int) -> None:
    if size > MAX_RESULT_SIZE:
        raise ExpressionError(f"result would exceed {MAX_RESULT_SIZE} characters or items")


def _is_sequence(value: object) -> bool:
    return isinstance(value, str | bytes | list | tuple)


def _weight(value: object) -> int:
    """Serialised size of a value (characters and items, shared references counted each time),
    measured without recursion and abandoned as soon as it passes the cap."""
    total = 0
    stack = [value]
    while stack:
        item = stack.pop()
        if isinstance(item, str | bytes):
            total += len(item)
        elif isinstance(item, list | tuple):
            total += len(item)
            stack.extend(item)
        elif isinstance(item, Mapping):
            total += len(item)
            stack.extend(item.keys())
            stack.extend(item.values())
        if total > MAX_RESULT_SIZE:
            return total
    return total


def _multiply(left: Any, right: Any) -> Any:  # noqa: ANN401
    """``*`` with bounded sequence repetition: checked before anything is allocated."""
    for sequence, count in ((left, right), (right, left)):
        if _is_sequence(sequence) and isinstance(count, int):
            _guard_size(_weight(sequence) * max(count, 0))
    return left * right


def _add(left: Any, right: Any) -> Any:  # noqa: ANN401
    if _is_sequence(left) and _is_sequence(right):
        _guard_size(_weight(left) + _weight(right))
    return left + right


_BINARY: dict[type[ast.operator], Callable[[Any, Any], Any]] = {
    ast.Add: _add,
    ast.Sub: operator.sub,
    ast.Mult: _multiply,
    ast.Div: operator.truediv,
    ast.FloorDiv: operator.floordiv,
    ast.Mod: operator.mod,
}
_COMPARE: dict[type[ast.cmpop], Callable[[Any, Any], bool]] = {
    ast.Eq: operator.eq,
    ast.NotEq: operator.ne,
    ast.Lt: operator.lt,
    ast.LtE: operator.le,
    ast.Gt: operator.gt,
    ast.GtE: operator.ge,
    ast.In: lambda a, b: a in b,
    ast.NotIn: lambda a, b: a not in b,
}
_FUNCTIONS: dict[str, Callable[..., Any]] = {
    "len": len,
    "str": str,
    "int": int,
    "float": float,
    "bool": bool,
    "abs": abs,
    "min": min,
    "max": max,
    "sum": sum,
}


def evaluate(expression: str, variables: Mapping[str, Any]) -> Any:  # noqa: ANN401
    if len(expression) > MAX_EXPRESSION_LENGTH:
        raise ExpressionError(f"expression longer than {MAX_EXPRESSION_LENGTH} characters")
    try:
        tree = ast.parse(expression.strip(), mode="eval")
    except SyntaxError as exc:
        raise ExpressionError(f"syntax error: {exc.msg}") from exc
    except (ValueError, RecursionError, MemoryError) as exc:  # NUL bytes, absurd nesting
        raise ExpressionError(f"cannot parse expression: {type(exc).__name__}") from exc
    if _depth(tree.body) > MAX_EXPRESSION_DEPTH:
        raise ExpressionError(f"expression nested deeper than {MAX_EXPRESSION_DEPTH} levels")
    try:
        result = _eval(tree.body, variables)
        _guard_size(_weight(result))
        return result
    except ExpressionError:
        raise
    except (Exception, RecursionError) as exc:  # noqa: BLE001 - every failure is typed
        raise ExpressionError(f"evaluation failed: {type(exc).__name__}: {exc}") from exc


def _depth(root: ast.AST) -> int:
    """Nesting depth of the parsed tree, measured without recursion."""
    deepest = 0
    stack: list[tuple[ast.AST, int]] = [(root, 1)]
    while stack:
        node, level = stack.pop()
        deepest = max(deepest, level)
        if deepest > MAX_EXPRESSION_DEPTH:
            break
        stack.extend((child, level + 1) for child in ast.iter_child_nodes(node))
    return deepest


def _eval(node: ast.expr, variables: Mapping[str, Any]) -> Any:  # noqa: ANN401, C901, PLR0911, PLR0912
    match node:
        case ast.Constant(value=value):
            return value
        case ast.Name(id=name):
            if name in ("true", "True"):
                return True
            if name in ("false", "False"):
                return False
            if name in ("null", "None"):
                return None
            if name not in variables:
                raise ExpressionError(f"unknown name {name!r}")
            return variables[name]
        case ast.Attribute(value=target, attr=attr):
            return _lookup(_eval(target, variables), attr)
        case ast.Subscript(value=target, slice=index):
            return _lookup(_eval(target, variables), _eval(index, variables))
        case ast.BoolOp(op=op, values=values):
            results = (_eval(v, variables) for v in values)
            return all(results) if isinstance(op, ast.And) else any(results)
        case ast.UnaryOp(op=ast.Not(), operand=operand):
            return not _eval(operand, variables)
        case ast.UnaryOp(op=ast.USub(), operand=operand):
            return -_eval(operand, variables)
        case ast.BinOp(left=left, op=op, right=right) if type(op) in _BINARY:
            return _BINARY[type(op)](_eval(left, variables), _eval(right, variables))
        case ast.Compare(left=left, ops=ops, comparators=comparators):
            current = _eval(left, variables)
            for cmp, comparator in zip(ops, comparators, strict=True):
                if type(cmp) not in _COMPARE:
                    raise ExpressionError(f"operator {type(cmp).__name__} is not allowed")
                right_value = _eval(comparator, variables)
                if not _COMPARE[type(cmp)](current, right_value):
                    return False
                current = right_value
            return True
        case ast.IfExp(test=test, body=body, orelse=orelse):
            return _eval(body if _eval(test, variables) else orelse, variables)
        case ast.List(elts=elts) | ast.Tuple(elts=elts):
            return [_eval(e, variables) for e in elts]
        case ast.Dict(keys=keys, values=values):
            return {
                _eval(k, variables): _eval(v, variables)
                for k, v in zip(keys, values, strict=True)
                if k is not None
            }
        case ast.Call(func=ast.Name(id=name), args=args, keywords=[]) if name in _FUNCTIONS:
            return _FUNCTIONS[name](*(_eval(a, variables) for a in args))
        case _:
            raise ExpressionError(f"{type(node).__name__} is not allowed in expressions")


def _lookup(target: Any, key: Any) -> Any:  # noqa: ANN401
    if isinstance(target, Mapping):
        if key not in target:
            raise ExpressionError(f"missing key {key!r}")
        return target[key]
    if isinstance(target, list | tuple) and isinstance(key, int):
        return target[key]
    raise ExpressionError(f"cannot look up {key!r} on {type(target).__name__}")
