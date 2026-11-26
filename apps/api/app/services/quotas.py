"""Quota enforcement and usage metering (ADR-017).

``admit_*`` run in the request's transaction: they lock the organization's subscription row,
measure usage, and raise ``QuotaExceededError`` if the plan has no room. The lock is held until
the caller commits the row it was admitted for, so two concurrent requests cannot both take the
last slot (the second waits for the first commit and then sees its row).

Metering is derived on demand from the source tables (see ``BillingRepository``). Downgrade
policy: a plan change applies immediately and nothing is ever deleted; an organization that is
above its new limits simply cannot start new runs or connect new accounts until its usage is back
below them (the monthly counters reset with the month, runs finish, accounts can be disconnected).
"""

import datetime as dt
import uuid
from dataclasses import dataclass

from sqlalchemy.orm import Session

from agentflow_execution.quota import (
    CONCURRENT_EXECUTIONS,
    EXECUTIONS,
    TOKENS,
    execution_refusal,
)
from app.models.enums import PlanKey
from app.repositories.billing import BillingRepository
from app.services.auth import Clock
from app.services.errors import QuotaExceededError
from app.services.plans import Plan, month_period, plan_for

INTEGRATIONS = "integrations"


@dataclass(frozen=True)
class Metric:
    resource: str
    used: int
    limit: int

    @property
    def exceeded(self) -> bool:
        return self.used >= self.limit


@dataclass(frozen=True)
class UsageSnapshot:
    plan: Plan
    period_start: dt.datetime
    period_end: dt.datetime
    metrics: tuple[Metric, ...]

    @property
    def over_limit(self) -> bool:
        """Usage is above a limit that was lowered by a downgrade (strictly more than allowed)."""
        return any(m.used > m.limit for m in self.metrics)


class QuotaService:
    def __init__(self, session: Session, organization_id: uuid.UUID, clock: Clock) -> None:
        self._org = organization_id
        self._clock = clock
        self._session = session
        self._repo = BillingRepository(session)

    def _period(self) -> tuple[dt.datetime, dt.datetime]:
        return month_period(self._clock())

    def _metrics(self, plan: Plan) -> tuple[Metric, ...]:
        start, end = self._period()
        return (
            Metric(
                EXECUTIONS,
                self._repo.count_executions(self._org, start, end),
                plan.max_executions_per_month,
            ),
            Metric(TOKENS, self._repo.sum_tokens(self._org, start, end), plan.max_tokens_per_month),
            Metric(
                CONCURRENT_EXECUTIONS,
                self._repo.count_active_executions(self._org),
                plan.max_concurrent_executions,
            ),
            Metric(INTEGRATIONS, self._repo.count_integrations(self._org), plan.max_integrations),
        )

    def _admit(self, resources: tuple[str, ...]) -> None:
        plan = plan_for(self._repo.lock_subscription(self._org).plan_key)
        for metric in self._metrics(plan):
            if metric.resource in resources and metric.exceeded:
                raise QuotaExceededError(metric.resource, metric.limit, metric.used, plan.key.value)

    def admit_execution(self) -> None:
        """Room for one more run: monthly runs, the token budget and concurrent runs.

        The decision is ``agentflow_execution.quota.execution_refusal``, the same function the
        worker calls for scheduled fires (ADR-015). The token budget is checked at start: a run
        that starts under budget may overshoot it (see docs/architecture/billing.md).
        """
        refusal = execution_refusal(self._session, self._org, self._clock())
        if refusal is not None:
            raise QuotaExceededError(
                refusal.resource, refusal.limit, refusal.used, refusal.plan
            )

    def admit_integration(self) -> None:
        self._admit((INTEGRATIONS,))

    def daily(self) -> list[tuple[dt.date, int, int]]:
        start, end = self._period()
        return self._repo.daily_usage(self._org, start, end)

    def snapshot(self) -> UsageSnapshot:
        """Current usage against the plan (a plain read: no lock, no row is created)."""
        subscription = self._repo.get_subscription(self._org)
        plan = plan_for(subscription.plan_key if subscription else PlanKey.FREE.value)
        start, end = self._period()
        return UsageSnapshot(plan, start, end, self._metrics(plan))
