"""Strict five-field cron expression check (minute hour day-of-month month day-of-week)."""

import re
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

_MONTHS = ["JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT", "NOV", "DEC"]
_DAYS = ["SUN", "MON", "TUE", "WED", "THU", "FRI", "SAT"]

# (low, high, names offset by low)
_FIELDS: list[tuple[int, int, list[str]]] = [
    (0, 59, []),
    (0, 23, []),
    (1, 31, []),
    (1, 12, _MONTHS),
    (0, 7, _DAYS),
]
_NUMBER = re.compile(r"^\d+$")


def _value(token: str, low: int, high: int, names: list[str]) -> int | None:
    if _NUMBER.match(token):
        number = int(token)
        return number if low <= number <= high else None
    if token.upper() in names:
        return names.index(token.upper()) + low
    return None


def _item_valid(item: str, low: int, high: int, names: list[str]) -> bool:
    base, slash, step = item.partition("/")
    if slash and (not _NUMBER.match(step) or int(step) < 1):
        return False
    if base == "*":
        return True
    first, dash, last = base.partition("-")
    start = _value(first, low, high, names)
    if start is None:
        return False
    if not dash:
        return True
    end = _value(last, low, high, names)
    return end is not None and start <= end


def is_valid_cron(expression: str) -> bool:
    fields = expression.split()
    if len(fields) != len(_FIELDS):
        return False
    return all(
        item != "" and _item_valid(item, low, high, names)
        for field, (low, high, names) in zip(fields, _FIELDS, strict=True)
        for item in field.split(",")
    )


def is_valid_timezone(name: str) -> bool:
    if name == "UTC":
        return True
    try:
        ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError, OSError):
        return False
    return True
