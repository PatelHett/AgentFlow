"""Deterministic schedule semantics: cron parsing and next-run computation (ADR-015).

Pure functions of (expression, timezone, reference instant). No clock, no I/O, no Temporal, so
the API can preview schedules server side and workflow code can reason about missed runs.

Semantics (chosen to match what Temporal Schedules do for the same ``cron_expressions`` and
``time_zone_name``, which the Temporal schedule tests verify against a real server):

* five fields: minute hour day-of-month month day-of-week; ``*``, lists, ranges, ``/step``,
  month and weekday names, weekday ``7`` = Sunday;
* a day must match day-of-month AND day-of-week (Temporal's rule; classic Vixie cron uses OR);
* a local time that does not exist (spring forward gap) is skipped for that day;
* a local time that occurs twice (fall back overlap) fires at each of its two instants.
"""

import datetime as dt
import re
from dataclasses import dataclass
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

MAX_PREVIEW = 50
# Longest gap between matching days that is searched: covers 8 years between leap days.
_HORIZON_DAYS = 366 * 9

_MONTHS = ["JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT", "NOV", "DEC"]
_DAYS = ["SUN", "MON", "TUE", "WED", "THU", "FRI", "SAT"]
_NUMBER = re.compile(r"^\d+$")


class InvalidScheduleError(ValueError):
    """The cron expression or timezone is not usable."""


@dataclass(frozen=True)
class CronSchedule:
    minutes: frozenset[int]
    hours: frozenset[int]
    days_of_month: frozenset[int]
    months: frozenset[int]
    days_of_week: frozenset[int]  # 0 = Sunday .. 6 = Saturday


def _value(token: str, low: int, high: int, names: list[str], offset: int) -> int:
    if _NUMBER.match(token):
        number = int(token)
    elif token.upper() in names:
        number = names.index(token.upper()) + offset
    else:
        raise InvalidScheduleError(f"invalid cron value {token!r}")
    if not low <= number <= high:
        raise InvalidScheduleError(f"cron value {token!r} is outside {low}-{high}")
    return number


def _field(text: str, low: int, high: int, names: list[str], offset: int) -> frozenset[int]:
    values: set[int] = set()
    for item in text.split(","):
        base, slash, step_text = item.partition("/")
        step = 1
        if slash:
            if not _NUMBER.match(step_text) or int(step_text) < 1:
                raise InvalidScheduleError(f"invalid cron step {step_text!r}")
            step = int(step_text)
        if base == "*":
            start, end = low, high
        else:
            first, dash, last = base.partition("-")
            start = _value(first, low, high, names, offset)
            if dash:
                end = _value(last, low, high, names, offset)
                if end < start:
                    raise InvalidScheduleError(f"invalid cron range {base!r}")
            else:
                end = high if slash else start  # "a/step" means a-high/step
        values.update(range(start, end + 1, step))
    return frozenset(values)


def parse_cron(expression: str) -> CronSchedule:
    fields = expression.split()
    if len(fields) != 5:
        raise InvalidScheduleError("a cron expression has five fields")
    minutes = _field(fields[0], 0, 59, [], 0)
    hours = _field(fields[1], 0, 23, [], 0)
    days_of_month = _field(fields[2], 1, 31, [], 1)
    months = _field(fields[3], 1, 12, _MONTHS, 1)
    weekdays = _field(fields[4], 0, 7, _DAYS, 0)
    return CronSchedule(minutes, hours, days_of_month, months, frozenset(d % 7 for d in weekdays))


def parse_timezone(name: str) -> ZoneInfo:
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError, OSError) as exc:
        raise InvalidScheduleError(f"unknown timezone {name!r}") from exc


def _instants(local: dt.datetime, zone: ZoneInfo) -> list[dt.datetime]:
    """UTC instants at which the zone's wall clock reads ``local``: none, one or two."""
    found: set[dt.datetime] = set()
    for fold in (0, 1):
        candidate = local.replace(tzinfo=zone, fold=fold)
        utc = candidate.astimezone(dt.UTC)
        if utc.astimezone(zone).replace(tzinfo=None) == local:
            found.add(utc)
    return sorted(found)


def next_runs(cron: str, timezone: str, *, after: dt.datetime, count: int) -> list[dt.datetime]:
    """The next ``count`` run instants (UTC) strictly after ``after``."""
    if after.tzinfo is None:
        raise ValueError("after must be timezone aware")
    if not 1 <= count <= MAX_PREVIEW:
        raise ValueError(f"count must be between 1 and {MAX_PREVIEW}")
    schedule = parse_cron(cron)
    zone = parse_timezone(timezone)
    times = [(h, m) for h in sorted(schedule.hours) for m in sorted(schedule.minutes)]
    first_day = after.astimezone(zone).date() - dt.timedelta(days=2)
    runs: list[dt.datetime] = []
    day, last_match = first_day, first_day
    while (day - last_match).days <= _HORIZON_DAYS:
        day += dt.timedelta(days=1)
        weekday = (day.weekday() + 1) % 7  # Python: Monday = 0; cron: Sunday = 0
        if (
            day.month not in schedule.months
            or day.day not in schedule.days_of_month
            or weekday not in schedule.days_of_week
        ):
            continue
        last_match = day
        today: list[dt.datetime] = []
        for hour, minute in times:
            local = dt.datetime(day.year, day.month, day.day, hour, minute)  # noqa: DTZ001
            today.extend(i for i in _instants(local, zone) if i > after)
        runs.extend(sorted(today))
        if len(runs) >= count:
            return runs[:count]
    if not runs:
        raise InvalidScheduleError("this schedule never fires")
    return runs[:count]


def _matches_day(schedule: CronSchedule, day: dt.date) -> bool:
    weekday = (day.weekday() + 1) % 7
    return (
        day.month in schedule.months
        and day.day in schedule.days_of_month
        and weekday in schedule.days_of_week
    )


def previous_run(cron: str, timezone: str, *, before: dt.datetime) -> dt.datetime | None:
    """The latest run instant (UTC) strictly before ``before``; None if there is none in range."""
    if before.tzinfo is None:
        raise ValueError("before must be timezone aware")
    schedule = parse_cron(cron)
    zone = parse_timezone(timezone)
    times = [(h, m) for h in sorted(schedule.hours) for m in sorted(schedule.minutes)]
    day = before.astimezone(zone).date() + dt.timedelta(days=2)
    for _ in range(_HORIZON_DAYS):
        day -= dt.timedelta(days=1)
        if not _matches_day(schedule, day):
            continue
        earlier = [
            i
            for hour, minute in times
            for i in _instants(dt.datetime(day.year, day.month, day.day, hour, minute), zone)  # noqa: DTZ001
            if i < before
        ]
        if earlier:
            return max(earlier)
    return None


@dataclass(frozen=True)
class LocalTimeAnomaly:
    """A cron time that daylight saving makes unusual: it does not exist, or happens twice."""

    kind: str  # "skipped" | "ambiguous"
    local: dt.datetime  # naive wall-clock time the expression asks for
    instant: dt.datetime  # skipped: the gap time read with the offset before the clock change


def local_time_anomalies(
    cron: str, timezone: str, *, after: dt.datetime, until: dt.datetime
) -> list[LocalTimeAnomaly]:
    """Skipped (spring forward) and ambiguous (fall back) occurrences whose instant lies in
    (``after``, ``until``]. For an ambiguous time the instant is the earlier of the two."""
    if after.tzinfo is None or until.tzinfo is None:
        raise ValueError("after and until must be timezone aware")
    schedule = parse_cron(cron)
    zone = parse_timezone(timezone)
    times = [(h, m) for h in sorted(schedule.hours) for m in sorted(schedule.minutes)]
    day = after.astimezone(zone).date() - dt.timedelta(days=2)
    last = until.astimezone(zone).date() + dt.timedelta(days=1)
    found: list[LocalTimeAnomaly] = []
    while day <= last:
        if _matches_day(schedule, day):
            for hour, minute in times:
                local = dt.datetime(day.year, day.month, day.day, hour, minute)  # noqa: DTZ001
                instants = _instants(local, zone)
                if not instants:
                    gap = local.replace(tzinfo=zone, fold=0).astimezone(dt.UTC)
                    if after < gap <= until:
                        found.append(LocalTimeAnomaly("skipped", local, gap))
                elif len(instants) == 2 and after < instants[0] <= until:
                    found.append(LocalTimeAnomaly("ambiguous", local, instants[0]))
        day += dt.timedelta(days=1)
    return found
