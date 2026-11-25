"""Plans and their limits (ADR-017). Defined in code: a change is a reviewed deploy, and the
limits are enforced server-side from here, never from anything the client sends."""

import datetime as dt
from dataclasses import dataclass

from app.models.enums import PlanKey


@dataclass(frozen=True)
class Plan:
    key: PlanKey
    name: str
    monthly_price_usd: int
    max_executions_per_month: int
    max_tokens_per_month: int  # prompt + completion tokens of agent steps (ADR-016 usage)
    max_integrations: int  # connected (not revoked) integration accounts
    max_concurrent_executions: int  # PENDING, RUNNING or WAITING_APPROVAL


PLANS: dict[PlanKey, Plan] = {
    PlanKey.FREE: Plan(
        key=PlanKey.FREE,
        name="Free",
        monthly_price_usd=0,
        max_executions_per_month=100,
        max_tokens_per_month=100_000,
        max_integrations=2,
        max_concurrent_executions=2,
    ),
    PlanKey.PRO: Plan(
        key=PlanKey.PRO,
        name="Pro",
        monthly_price_usd=49,
        max_executions_per_month=10_000,
        max_tokens_per_month=5_000_000,
        max_integrations=20,
        max_concurrent_executions=20,
    ),
}


def plan_for(key: str) -> Plan:
    return PLANS[PlanKey(key)]


def month_period(now: dt.datetime) -> tuple[dt.datetime, dt.datetime]:
    """The UTC calendar month containing ``now``: [start, end)."""
    utc = now.astimezone(dt.UTC)
    start = utc.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    end = (
        start.replace(year=start.year + 1, month=1)
        if start.month == 12
        else start.replace(month=start.month + 1)
    )
    return start, end
