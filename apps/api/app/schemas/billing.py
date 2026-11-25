import datetime as dt
from typing import Literal

from pydantic import BaseModel


class PlanSummary(BaseModel):
    key: str
    name: str


class PlanLimits(BaseModel):
    executions_per_month: int
    tokens_per_month: int
    integrations: int
    concurrent_executions: int


class PlanOffer(BaseModel):
    key: str
    name: str
    monthly_price_usd: int
    limits: PlanLimits


class MetricResponse(BaseModel):
    used: int
    limit: int
    remaining: int
    at_limit: bool  # no more of this resource can be started right now


class UsagePeriod(BaseModel):
    start: dt.datetime
    end: dt.datetime


class UsageResponse(BaseModel):
    plan: PlanSummary
    period: UsagePeriod
    metrics: dict[str, MetricResponse]
    # True when usage is above a limit lowered by a downgrade (data is kept, new runs are blocked)
    over_limit: bool


class DailyUsage(BaseModel):
    date: dt.date
    executions: int
    tokens: int


class BillingResponse(BaseModel):
    plan: PlanSummary
    provider: str
    available_plans: list[PlanOffer]


class CheckoutRequest(BaseModel):
    plan: Literal["free", "pro"]


class CheckoutResponse(BaseModel):
    checkout_url: str


class CancelResponse(BaseModel):
    status: str


class WebhookResponse(BaseModel):
    status: str  # processed | duplicate | ignored
