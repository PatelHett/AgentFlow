from typing import Annotated

from fastapi import APIRouter, Depends, Request, status
from fastapi.concurrency import run_in_threadpool
from sqlalchemy.orm import Session

from app.api.dependencies import get_clock, get_db_session, get_org_scope, get_settings
from app.api.rate_limits import rate_limited
from app.core.config import Settings
from app.models.enums import PlanKey
from app.repositories.scoped import OrgScope
from app.schemas.billing import (
    BillingResponse,
    CancelResponse,
    CheckoutRequest,
    CheckoutResponse,
    DailyUsage,
    UsageResponse,
    WebhookResponse,
)
from app.services.auth import Clock
from app.services.billing import BillingService
from app.services.billing_provider import SIGNATURE_HEADER, BillingProvider, MockBillingProvider
from app.services.billing_webhooks import WebhookService
from app.services.errors import BillingUnavailableError, NotFoundError

org_router = APIRouter(prefix="/organizations/{organization_id}", tags=["billing"])
# Called by the billing provider, not by a user: authenticated by the webhook signature alone.
webhook_router = APIRouter(prefix="/billing", tags=["billing"])


def get_billing_provider(settings: Annotated[Settings, Depends(get_settings)]) -> BillingProvider:
    secret = settings.billing_webhook_secret
    return MockBillingProvider(
        secret.get_secret_value() if secret else "", settings.billing_webhook_tolerance_seconds
    )


def get_billing_service(
    scope: Annotated[OrgScope, Depends(get_org_scope)],
    session: Annotated[Session, Depends(get_db_session)],
    clock: Annotated[Clock, Depends(get_clock)],
    provider: Annotated[BillingProvider, Depends(get_billing_provider)],
) -> BillingService:
    return BillingService(session, scope, clock, provider)


ServiceDep = Annotated[BillingService, Depends(get_billing_service)]


@org_router.get("/usage", response_model=UsageResponse)
def get_usage(service: ServiceDep) -> UsageResponse:
    return service.usage()


@org_router.get("/usage/daily", response_model=list[DailyUsage])
def get_daily_usage(service: ServiceDep) -> list[DailyUsage]:
    return service.daily_usage()


@org_router.get("/billing", response_model=BillingResponse)
def get_billing(service: ServiceDep) -> BillingResponse:
    return service.overview()


@org_router.post("/billing/checkout", response_model=CheckoutResponse)
def start_checkout(body: CheckoutRequest, service: ServiceDep) -> CheckoutResponse:
    return service.start_checkout(PlanKey(body.plan))


@org_router.post(
    "/billing/cancel", response_model=CancelResponse, status_code=status.HTTP_202_ACCEPTED
)
def cancel_subscription(service: ServiceDep) -> CancelResponse:
    return service.cancel()


@webhook_router.post(
    "/webhooks/{provider}",
    response_model=WebhookResponse,
    dependencies=[Depends(rate_limited("webhook"))],
)
async def receive_webhook(
    provider: str,
    request: Request,
    session: Annotated[Session, Depends(get_db_session)],
    clock: Annotated[Clock, Depends(get_clock)],
    settings: Annotated[Settings, Depends(get_settings)],
    billing_provider: Annotated[BillingProvider, Depends(get_billing_provider)],
) -> WebhookResponse:
    secret = settings.billing_webhook_secret
    if secret is None or not secret.get_secret_value():
        raise BillingUnavailableError("no webhook secret configured")  # never accept unsigned
    if provider != billing_provider.name:
        raise NotFoundError("billing provider")
    raw_body = await request.body()  # the exact bytes the signature covers
    outcome = await run_in_threadpool(
        WebhookService(session, billing_provider, clock).handle,
        raw_body,
        request.headers.get(SIGNATURE_HEADER),
    )
    return WebhookResponse(status=outcome)
