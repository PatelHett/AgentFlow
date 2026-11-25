"""Seam 1: schedule semantics as deterministic logic (no Temporal, no database, no clock).

``next_runs`` is the server-side preview of a schedule: a cron expression, an IANA timezone and
a reference instant give the next UTC instants. Expected values are written out by hand from the
calendar (and, for the daylight-saving cases, cross-checked against Temporal in the Temporal
schedule tests), never recomputed with the code under test.
"""

import datetime as dt

import pytest

from agentflow_execution import InvalidScheduleError, next_runs

UTC = dt.UTC


def at(year: int, month: int, day: int, hour: int = 0, minute: int = 0) -> dt.datetime:
    return dt.datetime(year, month, day, hour, minute, tzinfo=UTC)


def iso(runs: list[dt.datetime]) -> list[str]:
    return [r.astimezone(UTC).strftime("%Y-%m-%d %H:%M") for r in runs]


def test_a_daily_schedule_previews_the_next_days_in_order() -> None:
    runs = next_runs("0 9 * * *", "UTC", after=at(2026, 11, 25, 10), count=3)

    assert iso(runs) == ["2026-11-26 09:00", "2026-11-27 09:00", "2026-11-28 09:00"]


def test_a_run_exactly_at_the_reference_instant_is_not_in_the_future() -> None:
    runs = next_runs("0 9 * * *", "UTC", after=at(2026, 11, 25, 9), count=1)

    assert iso(runs) == ["2026-11-26 09:00"]


def test_a_weekday_schedule_skips_the_weekend() -> None:
    # 2026-11-27 is a Friday; the next weekday after it is Monday the 30th.
    runs = next_runs("30 8 * * MON-FRI", "UTC", after=at(2026, 11, 27, 9), count=3)

    assert iso(runs) == ["2026-11-30 08:30", "2026-12-01 08:30", "2026-12-02 08:30"]


def test_a_weekly_schedule_runs_once_a_week_and_sunday_may_be_zero_or_seven() -> None:
    sunday_zero = next_runs("0 6 * * 0", "UTC", after=at(2026, 11, 25), count=2)
    sunday_seven = next_runs("0 6 * * 7", "UTC", after=at(2026, 11, 25), count=2)

    assert iso(sunday_zero) == ["2026-11-29 06:00", "2026-12-06 06:00"]
    assert sunday_seven == sunday_zero


def test_steps_lists_and_month_names() -> None:
    assert iso(next_runs("*/20 9 * * *", "UTC", after=at(2026, 11, 25, 9), count=3)) == [
        "2026-11-25 09:20",
        "2026-11-25 09:40",
        "2026-11-26 09:00",
    ]
    assert iso(next_runs("0 0 1 jan,JUN *", "UTC", after=at(2026, 11, 25), count=3)) == [
        "2027-01-01 00:00",
        "2027-06-01 00:00",
        "2028-01-01 00:00",
    ]


def test_day_of_month_and_day_of_week_must_both_match() -> None:
    # Friday the 13th: both fields restrict the day, and a day must satisfy both (as in Temporal).
    runs = next_runs("0 0 13 * 5", "UTC", after=at(2026, 11, 25), count=3)

    assert iso(runs) == ["2027-08-13 00:00", "2028-10-13 00:00", "2029-04-13 00:00"]


def test_a_timezone_moves_the_utc_instant() -> None:
    # 09:00 in New York is 14:00 UTC in winter (EST, -5) and 13:00 UTC in summer (EDT, -4).
    winter = next_runs("0 9 * * *", "America/New_York", after=at(2026, 12, 1), count=1)
    summer = next_runs("0 9 * * *", "America/New_York", after=at(2027, 7, 1), count=1)
    kolkata = next_runs("0 9 * * *", "Asia/Kolkata", after=at(2026, 12, 1), count=1)

    assert iso(winter) == ["2026-12-01 14:00"]
    assert iso(summer) == ["2027-07-01 13:00"]
    assert iso(kolkata) == ["2026-12-01 03:30"]  # +05:30: 09:00 local is 03:30 UTC


def test_a_daily_local_time_keeps_its_wall_clock_across_a_dst_change() -> None:
    # US spring forward is 2027-03-14: 09:00 local is 14:00 UTC on the 13th and 13:00 UTC on 14th.
    runs = next_runs("0 9 * * *", "America/New_York", after=at(2027, 3, 13), count=3)

    assert iso(runs) == ["2027-03-13 14:00", "2027-03-14 13:00", "2027-03-15 13:00"]


def test_a_nonexistent_local_time_is_skipped_that_day() -> None:
    # 02:30 does not exist on 2027-03-14 in New York (clocks jump 02:00 -> 03:00).
    runs = next_runs("30 2 * * *", "America/New_York", after=at(2027, 3, 13, 6), count=3)

    assert iso(runs) == ["2027-03-13 07:30", "2027-03-15 06:30", "2027-03-16 06:30"]


def test_an_ambiguous_local_time_fires_at_each_of_its_two_instants() -> None:
    # 01:30 happens twice on 2027-11-07 in New York (EDT, then EST after the clocks fall back).
    runs = next_runs("30 1 * * *", "America/New_York", after=at(2027, 11, 6), count=4)

    assert iso(runs) == [
        "2027-11-06 05:30",
        "2027-11-07 05:30",
        "2027-11-07 06:30",
        "2027-11-08 06:30",
    ]


def test_half_hour_dst_shifts_are_handled() -> None:
    # Lord Howe Island shifts by 30 minutes: DST (+11:00) ended on 2027-04-04 02:00 local.
    before = next_runs("0 12 * * *", "Australia/Lord_Howe", after=at(2027, 4, 1), count=1)
    after = next_runs("0 12 * * *", "Australia/Lord_Howe", after=at(2027, 4, 5), count=1)

    assert iso(before) == ["2027-04-01 01:00"]  # 12:00 at +11:00
    assert iso(after) == ["2027-04-05 01:30"]  # 12:00 at +10:30


@pytest.mark.parametrize(
    "expression",
    [
        "",
        "* * * *",
        "* * * * * *",
        "60 * * * *",
        "* 24 * * *",
        "* * 0 * *",
        "* * * 13 *",
        "* * * * 8",
        "*/0 * * * *",
        "5-1 * * * *",
        "a * * * *",
        "@daily",
        "* * * * MON-XYZ",
    ],
)
def test_malformed_cron_expressions_are_rejected(expression: str) -> None:
    with pytest.raises(InvalidScheduleError):
        next_runs(expression, "UTC", after=at(2026, 1, 1), count=1)


def test_an_unknown_timezone_is_rejected() -> None:
    with pytest.raises(InvalidScheduleError):
        next_runs("0 9 * * *", "Mars/Olympus_Mons", after=at(2026, 1, 1), count=1)


def test_an_expression_that_can_never_fire_is_rejected() -> None:
    with pytest.raises(InvalidScheduleError, match="never"):
        next_runs("0 0 30 2 *", "UTC", after=at(2026, 1, 1), count=1)


def test_a_leap_day_schedule_finds_the_next_leap_years() -> None:
    runs = next_runs("0 0 29 2 *", "UTC", after=at(2026, 1, 1), count=2)

    assert iso(runs) == ["2028-02-29 00:00", "2032-02-29 00:00"]


def test_the_reference_instant_must_be_timezone_aware() -> None:
    with pytest.raises(ValueError, match="aware"):
        next_runs("0 9 * * *", "UTC", after=dt.datetime(2026, 1, 1), count=1)  # noqa: DTZ001


def test_the_preview_count_is_bounded() -> None:
    with pytest.raises(ValueError, match="count"):
        next_runs("* * * * *", "UTC", after=at(2026, 1, 1), count=0)
    assert len(next_runs("* * * * *", "UTC", after=at(2026, 1, 1), count=50)) == 50
    with pytest.raises(ValueError, match="count"):
        next_runs("* * * * *", "UTC", after=at(2026, 1, 1), count=51)


@pytest.mark.parametrize(
    "expression",
    [
        "* * * * *",
        "0 9 * * MON-FRI",
        "*/15 8-18 * * 1-5",
        "0 0 1 jan,jun *",
        "5/20 0 1 1 *",
        "0 6 * * 7",
    ],
)
def test_every_expression_the_workflow_validator_accepts_is_schedulable(expression: str) -> None:
    from workflow_validation.cron import is_valid_cron

    assert is_valid_cron(expression)
    assert next_runs(expression, "UTC", after=at(2026, 1, 1), count=1)
