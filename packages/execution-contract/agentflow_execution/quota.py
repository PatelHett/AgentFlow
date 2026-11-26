"""Plans, limits and execution admission: the one definition both the API and the worker use.

ADR-017 enforces the plan when a run starts. The API starts manual runs; the worker starts
scheduled ones (ADR-015), and the worker may not import the API. So the plan table, the usage
measurements and the admission decision live here, in plain SQL over the migrated schema, and
both sides call the same functions (the API through its session, the worker through its
connection). ``execution_refusal`` locks the organization's subscription row
(``SELECT ... FOR UPDATE``) and holds it until the caller commits the row it admitted, so two
concurrent starters cannot both take the last slot.
"""

import datetime as dt
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from enum import StrEnum

from sqlalchemy import Connection, bindparam, text
from sqlalchemy.orm import Session

EXECUTIONS = "executions"
TOKENS = "tokens"
CONCURRENT_EXECUTIONS = "concurrent_executions"

# Rows that never ran do not count against the monthly run limit: dispatch failures (the engine
# never accepted them), scheduled fires that were dropped (missed, archived workflow, skipped by
# a daylight-saving gap) and fires refused by this very admission.
NEVER_RAN = (
    "DispatchFailed",
    "MissedSchedule",
    "WorkflowArchived",
    "QuotaExceeded",
    "DstSkipped",
)
ACTIVE_STATUSES = ("PENDING", "RUNNING", "WAITING_APPROVAL")


class PlanKey(StrEnum):
    FREE = "free"
    PRO = "pro"


@dataclass(frozen=True)
class Plan:
    key: PlanKey
    name: str
    monthly_price_usd: int
    max_executions_per_month: int
    max_tokens_per_month: int  # prompt + completion tokens of agent steps (ADR-016 usage)
    max_integrations: int  # connected (not revoked) integration accounts
    max_concurrent_executions: int  # PENDING, RUNNING or WAITING_APPROVAL
    max_memory_entries: int = 5_000  # persistent memory entries of the organization (ADR-026)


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
        max_memory_entries=100_000,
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


# A SQLAlchemy ``Session`` or ``Connection``: both run the same statements.
Executor = Connection | Session

_LOCK = text(
    "INSERT INTO organization_subscriptions (organization_id, plan_key) "
    "VALUES (:org, 'free') ON CONFLICT (organization_id) DO NOTHING"
)
_PLAN = text(
    "SELECT plan_key FROM organization_subscriptions WHERE organization_id = :org FOR UPDATE"
)
_COUNT_EXECUTIONS = text(
    "SELECT count(*) FROM workflow_executions WHERE organization_id = :org "
    "AND created_at >= :start AND created_at < :end "
    "AND (error->>'type' IS NULL OR error->>'type' NOT IN :never_ran)"
).bindparams(bindparam("never_ran", expanding=True))
_COUNT_ACTIVE = text(
    "SELECT count(*) FROM workflow_executions WHERE organization_id = :org AND status IN :active"
).bindparams(bindparam("active", expanding=True))
# A stored usage value counts only when it is a plain non-negative number of at most 15 digits: a
# bare cast would let one malformed row fail every usage query of the organization.
_SUM_TOKENS = text(
    "SELECT coalesce(sum("
    "case when details->>'prompt_tokens' ~ '^[0-9]{1,15}(\\.[0-9]+)?$' "
    "then trunc((details->>'prompt_tokens')::numeric)::bigint else 0 end "
    "+ case when details->>'completion_tokens' ~ '^[0-9]{1,15}(\\.[0-9]+)?$' "
    "then trunc((details->>'completion_tokens')::numeric)::bigint else 0 end"
    "), 0) FROM execution_steps "
    "WHERE organization_id = :org AND created_at >= :start AND created_at < :end"
)


def lock_plan(db: Executor, organization_id: uuid.UUID) -> Plan:
    """The organization's plan, with its subscription row locked until the transaction ends.

    Creates the free-plan row first if needed; two concurrent first uses race on the unique
    constraint, and ON CONFLICT DO NOTHING lets the loser wait and then lock the winner's row.
    """
    db.execute(_LOCK, {"org": organization_id})
    return plan_for(str(db.execute(_PLAN, {"org": organization_id}).scalar_one()))


def count_executions(
    db: Executor, organization_id: uuid.UUID, start: dt.datetime, end: dt.datetime
) -> int:
    params = {"org": organization_id, "start": start, "end": end, "never_ran": list(NEVER_RAN)}
    return int(db.execute(_COUNT_EXECUTIONS, params).scalar_one())


def count_active_executions(db: Executor, organization_id: uuid.UUID) -> int:
    params = {"org": organization_id, "active": list(ACTIVE_STATUSES)}
    return int(db.execute(_COUNT_ACTIVE, params).scalar_one())


def sum_tokens(
    db: Executor, organization_id: uuid.UUID, start: dt.datetime, end: dt.datetime
) -> int:
    params = {"org": organization_id, "start": start, "end": end}
    return int(db.execute(_SUM_TOKENS, params).scalar_one())


@dataclass(frozen=True)
class Refusal:
    resource: str
    limit: int
    used: int
    plan: str

    @property
    def message(self) -> str:
        return (
            f"the {self.plan} plan's {self.resource.replace('_', ' ')} limit of "
            f"{self.limit} is reached ({self.used} used)"
        )


def execution_refusal(db: Executor, organization_id: uuid.UUID, now: dt.datetime) -> Refusal | None:
    """None if the plan has room for one more run, else the first limit that is reached.

    Checks the monthly runs, the token budget and the concurrent runs, in that order. Locks the
    subscription row: the caller must commit (or roll back) the row it was admitted for.
    """
    plan = lock_plan(db, organization_id)
    start, end = month_period(now)
    checks: tuple[tuple[str, Callable[[], int], int], ...] = (
        (
            EXECUTIONS,
            lambda: count_executions(db, organization_id, start, end),
            plan.max_executions_per_month,
        ),
        (TOKENS, lambda: sum_tokens(db, organization_id, start, end), plan.max_tokens_per_month),
        (
            CONCURRENT_EXECUTIONS,
            lambda: count_active_executions(db, organization_id),
            plan.max_concurrent_executions,
        ),
    )
    for resource, measure, limit in checks:
        used = measure()
        if used >= limit:
            return Refusal(resource, limit, used, plan.key.value)
    return None
