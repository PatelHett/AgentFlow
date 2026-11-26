"""Applying billing webhook events (ADR-017), exactly once.

Safety properties:
- Authenticity is established by the provider adapter before anything else happens.
- Idempotency: the event id is inserted into ``billing_webhook_events`` (unique per provider) in
  the same transaction as the plan change. A duplicate or replayed delivery inserts nothing and
  changes nothing, whichever request wins a race (the loser waits for the winner's commit).
- The organization's subscription row is locked first, so plan changes are serialized with quota
  decisions and with each other.
"""

import datetime as dt
import logging

from sqlalchemy.orm import Session

from app.models import Organization
from app.models.enums import PlanKey
from app.repositories.billing import BillingRepository
from app.services.auth import Clock
from app.services.billing_provider import BillingEvent, BillingProvider
from app.services.errors import PayloadTooLargeError, WebhookRejectedError

logger = logging.getLogger(__name__)

MAX_BODY_BYTES = 64 * 1024
FUTURE_SKEW = dt.timedelta(minutes=5)  # tolerated clock difference with the provider
PROCESSED, DUPLICATE, IGNORED = "processed", "duplicate", "ignored"

UPDATED = "subscription.updated"  # data.plan is the new plan
CANCELED = "subscription.canceled"  # back to the free plan


def _target_plan(event: BillingEvent) -> PlanKey | None:
    if event.type == CANCELED:
        return PlanKey.FREE
    if event.type == UPDATED:
        try:
            return PlanKey(event.plan or "")
        except ValueError as exc:
            raise WebhookRejectedError("unknown plan") from exc
    return None


class WebhookService:
    def __init__(self, session: Session, provider: BillingProvider, clock: Clock) -> None:
        self._db = session
        self._provider = provider
        self._clock = clock
        self._repo = BillingRepository(session)

    def handle(self, raw_body: bytes, signature_header: str | None) -> str:
        if len(raw_body) > MAX_BODY_BYTES:
            raise PayloadTooLargeError("body too large")
        event = self._provider.parse_webhook(
            raw_body=raw_body, signature_header=signature_header, now=self._clock()
        )
        plan = _target_plan(event)
        if event.created_at > self._clock() + FUTURE_SKEW:
            # An event "from the future" would freeze the ordering watermark: refuse it.
            raise WebhookRejectedError("event time is in the future")
        if self._db.get(Organization, event.organization_id) is None:
            logger.warning("billing event %s for an unknown organization", event.id)
            return IGNORED
        subscription = self._repo.lock_subscription(event.organization_id)
        stale = (
            plan is not None
            and subscription.last_event_at is not None
            and event.created_at < subscription.last_event_at
        )
        outcome = "stale" if stale else ("ignored" if plan is None else "processed")
        if not self._repo.record_webhook_event(
            organization_id=event.organization_id,
            provider=self._provider.name,
            event_id=event.id,
            event_type=event.type,
            outcome=outcome,
        ):
            self._db.rollback()
            return DUPLICATE
        if plan is None or stale:
            # Recorded, nothing to apply. A stale event is an older one that arrived late (new id,
            # fresh signature): applying it would undo a newer plan change.
            self._db.commit()
            return IGNORED
        subscription.last_event_at = event.created_at
        subscription.plan_key = plan.value
        subscription.provider = self._provider.name
        if event.customer_id:
            subscription.provider_customer_id = event.customer_id
        if event.subscription_id:
            subscription.provider_subscription_id = event.subscription_id
        self._db.commit()
        return PROCESSED
