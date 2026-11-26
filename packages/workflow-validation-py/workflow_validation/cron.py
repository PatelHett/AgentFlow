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
_NUMBER = re.compile(r"[0-9]+")


def _value(token: str, low: int, high: int, names: list[str]) -> int | None:
    if _NUMBER.fullmatch(token):
        number = int(token)
        return number if low <= number <= high else None
    if token.upper() in names:
        return names.index(token.upper()) + low
    return None


def _item_valid(item: str, low: int, high: int, names: list[str]) -> bool:
    base, slash, step = item.partition("/")
    if slash and (not _NUMBER.fullmatch(step) or int(step) < 1):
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


_DAYS_IN_MONTH = [31, 29, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31]  # February counted as 29


def _expand(field: str, low: int, high: int, names: list[str]) -> set[int]:
    """Values selected by a field already accepted by ``is_valid_cron``."""
    selected: set[int] = set()
    for item in field.split(","):
        base, _, step = item.partition("/")
        if base == "*":
            start, end = low, high
        else:
            first, dash, last = base.partition("-")
            start = _value(first, low, high, names) or 0
            end = (_value(last, low, high, names) or 0) if dash else start
            if not dash and step:
                end = high
        selected.update(range(start, end + 1, int(step) if step else 1))
    return selected


def never_fires(expression: str) -> bool:
    """True when day-of-month and month can never coincide (e.g. ``0 0 31 2 *``).

    Only judged when day-of-week is ``*``: otherwise cron fires on either the date or the weekday.
    """
    if not is_valid_cron(expression):
        return False
    _, _, dom, month, dow = expression.split()
    if dow != "*":
        return False
    days = _expand(dom, *_FIELDS[2])
    months = _expand(month, *_FIELDS[3])
    return not any(day <= _DAYS_IN_MONTH[m - 1] for m in months for day in days)
