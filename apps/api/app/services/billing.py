"""Usage dashboards and the billing overview of one organization (ADR-017)."""

from sqlalchemy.orm import Session

from app.models.enums import PlanKey
from app.repositories.billing import BillingRepository
from app.repositories.scoped import OrgScope
from app.schemas.billing import (
    BillingResponse,
    CancelResponse,
    CheckoutResponse,
    DailyUsage,
    MetricResponse,
    PlanLimits,
    PlanOffer,
    PlanSummary,
    UsagePeriod,
    UsageResponse,
)
from app.services.auth import Clock
from app.services.authorization import Permission, require
from app.services.billing_provider import BillingProvider
from app.services.errors import ConflictError
from app.services.plans import PLANS, Plan, plan_for
from app.services.quotas import QuotaService


def _summary(plan: Plan) -> PlanSummary:
    return PlanSummary(key=plan.key.value, name=plan.name)


class BillingService:
    def __init__(
        self, session: Session, scope: OrgScope, clock: Clock, provider: BillingProvider
    ) -> None:
        self._scope = scope
        self._provider = provider
        self._repo = BillingRepository(session)
        self._quotas = QuotaService(session, scope.organization_id, clock)

    def usage(self) -> UsageResponse:
        require(self._scope, Permission.USAGE_READ)
        snapshot = self._quotas.snapshot()
        return UsageResponse(
            plan=_summary(snapshot.plan),
            period=UsagePeriod(start=snapshot.period_start, end=snapshot.period_end),
            metrics={
                m.resource: MetricResponse(
                    used=m.used,
                    limit=m.limit,
                    remaining=max(m.limit - m.used, 0),
                    at_limit=m.exceeded,
                )
                for m in snapshot.metrics
            },
            over_limit=snapshot.over_limit,
        )

    def daily_usage(self) -> list[DailyUsage]:
        require(self._scope, Permission.USAGE_READ)
        return [
            DailyUsage(date=day, executions=runs, tokens=tokens)
            for day, runs, tokens in self._quotas.daily()
        ]

    def overview(self) -> BillingResponse:
        require(self._scope, Permission.BILLING_READ)
        return BillingResponse(
            plan=_summary(self._current_plan()),
            provider=self._provider.name,
            available_plans=[
                PlanOffer(
                    key=p.key.value,
                    name=p.name,
                    monthly_price_usd=p.monthly_price_usd,
                    limits=PlanLimits(
                        executions_per_month=p.max_executions_per_month,
                        tokens_per_month=p.max_tokens_per_month,
                        integrations=p.max_integrations,
                        concurrent_executions=p.max_concurrent_executions,
                    ),
                )
                for p in PLANS.values()
            ],
        )

    def _current_plan(self) -> Plan:
        subscription = self._repo.get_subscription(self._scope.organization_id)
        return plan_for(subscription.plan_key if subscription else PlanKey.FREE.value)

    def start_checkout(self, plan: PlanKey) -> CheckoutResponse:
        """Hand the owner to the provider's checkout. The plan changes only when the provider's
        webhook confirms the payment, never because of this call."""
        require(self._scope, Permission.BILLING_MANAGE)
        if plan is PlanKey.FREE:
            raise ConflictError("the free plan needs no checkout; cancel the subscription instead")
        if self._current_plan().key is plan:
            raise ConflictError("already on this plan")
        url = self._provider.create_checkout(self._scope.organization_id, plan)
        return CheckoutResponse(checkout_url=url)

    def cancel(self) -> CancelResponse:
        """Ask the provider to cancel; the downgrade to free happens on its webhook."""
        require(self._scope, Permission.BILLING_MANAGE)
        if self._current_plan().key is PlanKey.FREE:
            raise ConflictError("there is no paid subscription to cancel")
        self._provider.cancel_subscription(self._scope.organization_id)
        return CancelResponse(status="cancellation_requested")
