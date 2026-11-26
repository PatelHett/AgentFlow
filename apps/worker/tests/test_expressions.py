"""The expression evaluator at its public interface: whitelist escapes and resource exhaustion."""

import time

import pytest

from worker.expressions import ExpressionError, evaluate

ESCAPES = [
    "().__class__",
    "x.__class__",
    "x.__class__.__mro__",
    "''.join(['a'])",
    "__import__('os')",
    "open('/etc/passwd')",
    "eval('1')",
    "exec('1')",
    "[i for i in range(3)]",
    "{i: i for i in x}",
    "(i for i in x)",
    "lambda: 1",
    "x if (y := 1) else 2",
    "len.__call__(x)",
    "str(x).upper()",
    "x ** 2",
    "x[0:2]",
    "f'{x}'",
    "x is None",
    "await x",
    "x.a.__class__",
    "x['__class__']",
]


@pytest.mark.parametrize("expression", ESCAPES)
def test_whitelist_escapes_are_typed_errors(expression: str) -> None:
    with pytest.raises(ExpressionError):
        evaluate(expression, {"x": {"a": 1}, "y": 2})


def test_normal_expressions_still_work() -> None:
    variables = {"input": {"n": 3, "name": "ab"}, "items": [1, 2, 3]}
    assert evaluate("input.n * 2 + 1", variables) == 7
    assert evaluate("'ab' * 3", variables) == "ababab"
    assert evaluate("[0] * 3", variables) == [0, 0, 0]
    assert evaluate("len(items) > 2 and input.name == 'ab'", variables) is True
    assert evaluate("'a' + 'b'", variables) == "ab"
    assert evaluate("items + [4]", variables) == [1, 2, 3, 4]


DOS = [
    "'a' * 999999999",
    "[0] * 999999999",
    "('a' * 99999999) * 99999999",
    "999999999 * 'a'",
    "(('a' * 10000) * 10000) * 10000",
    "[0] * 100000 * 100000",
    "[0] * -1 * 'a' * 999999999",
    "str('a' * 999999999)",
    "[[0] * 99999] * 99999",
]


@pytest.mark.parametrize("expression", DOS)
def test_resource_exhaustion_is_a_typed_error_and_fast(expression: str) -> None:
    started = time.monotonic()
    with pytest.raises(ExpressionError):
        evaluate(expression, {})
    assert time.monotonic() - started < 2


@pytest.mark.parametrize(
    "expression",
    [
        "(" * 100000 + "1" + ")" * 100000,
        "-" * 900 + "1",
        "[" * 500 + "]" * 500,
        "not " * 240 + "x",
        "-" * 5000 + "1",
        "x" + "[0]" * 300,
        "\x00",
    ],
)
def test_deep_nesting_and_junk_are_typed_errors(expression: str) -> None:
    with pytest.raises(ExpressionError):
        evaluate(expression, {"x": 1})


def test_results_built_from_large_variables_are_bounded() -> None:
    big = "x" * 400_000
    with pytest.raises(ExpressionError):
        evaluate("v + v + v", {"v": big})
    with pytest.raises(ExpressionError):
        evaluate("v * 3", {"v": big})
    with pytest.raises(ExpressionError):
        evaluate("w + w + w", {"w": [0] * 400_000})
