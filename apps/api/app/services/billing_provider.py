"""The billing-provider port and its mock implementation (ADR-017).

The application depends only on ``BillingProvider``; a real provider (Stripe, Paddle...) is one
more adapter. Nothing here makes a network call: the mock builds fake checkout URLs and verifies
webhooks locally, so tests and local development need no payment account.

Webhook authenticity (the mock's scheme, modelled on common providers): the header
``X-Billing-Signature: t=<unix seconds>,v1=<hex>`` where ``v1`` is HMAC-SHA256 over
``"<t>." + raw request body`` keyed with ``AGENTFLOW_BILLING_WEBHOOK_SECRET``. The MAC is compared
in constant time, and ``t`` must be within the tolerance of the server clock, so a captured
request cannot be replayed later. (Replays inside the window are handled by event-id idempotency.)
"""

import datetime as dt
import hashlib
import hmac
import json
import logging
import math
import uuid
from dataclasses import dataclass
from typing import Any, Protocol

from app.models.enums import PlanKey
from app.services.errors import WebhookRejectedError

SIGNATURE_HEADER = "X-Billing-Signature"

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class BillingEvent:
    """A provider event, already authenticated and parsed."""

    id: str
    type: str
    organization_id: uuid.UUID
    created_at: dt.datetime  # when the provider created the event (event time, not arrival time)
    plan: str | None = None
    customer_id: str | None = None
    subscription_id: str | None = None


class BillingProvider(Protocol):
    name: str

    def create_checkout(self, organization_id: uuid.UUID, plan: PlanKey) -> str:
        """A URL where the customer pays for ``plan``. The plan only changes when the provider
        later sends the matching webhook event."""
        ...

    def cancel_subscription(self, organization_id: uuid.UUID) -> None:
        """Ask the provider to cancel; the downgrade happens on the resulting webhook event."""
        ...

    def parse_webhook(
        self, *, raw_body: bytes, signature_header: str | None, now: dt.datetime
    ) -> BillingEvent:
        """Authenticate and parse a webhook. Raises ``WebhookRejectedError`` for anything that is
        forged, stale, malformed or unsigned."""
        ...


def sign_payload(secret: str, timestamp: int, raw_body: bytes) -> str:
    mac = hmac.new(secret.encode(), f"{timestamp}.".encode() + raw_body, hashlib.sha256)
    return mac.hexdigest()


def _reject(reason: str) -> WebhookRejectedError:
    """One uniform error for every authenticity failure, so the response (and the exception text)
    does not tell a caller whether the MAC, the timestamp or the format was wrong. The reason is
    logged for operators; the header, MAC and secret never are."""
    logger.warning("billing webhook rejected: %s", reason)
    return WebhookRejectedError("invalid webhook signature")


def _parse_header(header: str | None) -> tuple[int, str]:
    if not header or len(header) > 512:
        raise _reject("missing_signature")
    fields = dict(part.split("=", 1) for part in header.split(",") if "=" in part)
    try:
        return int(fields["t"]), fields["v1"]
    except (KeyError, ValueError) as exc:
        raise _reject("malformed_signature") from exc


class MockBillingProvider:
    name = "mock"

    def __init__(self, webhook_secret: str, tolerance_seconds: int) -> None:
        self._secret = webhook_secret
        self._tolerance = tolerance_seconds

    def create_checkout(self, organization_id: uuid.UUID, plan: PlanKey) -> str:
        return f"https://billing.mock.invalid/checkout?org={organization_id}&plan={plan.value}"

    def cancel_subscription(self, organization_id: uuid.UUID) -> None:
        return None  # a real adapter calls the provider; the mock acts via test webhooks

    def parse_webhook(
        self, *, raw_body: bytes, signature_header: str | None, now: dt.datetime
    ) -> BillingEvent:
        timestamp, mac = _parse_header(signature_header)
        expected = sign_payload(self._secret, timestamp, raw_body)
        if not hmac.compare_digest(expected.encode(), mac.encode()):
            raise _reject("bad_signature")
        if abs(now.timestamp() - timestamp) > self._tolerance:
            raise _reject("stale_signature")
        return _parse_event(raw_body)


def _event_time(value: Any) -> dt.datetime:  # noqa: ANN401
    if isinstance(value, bool) or not isinstance(value, int | float) or not math.isfinite(value):
        raise ValueError("created must be a unix timestamp")
    return dt.datetime.fromtimestamp(value, tz=dt.UTC)


def _parse_event(raw_body: bytes) -> BillingEvent:
    try:
        payload: Any = json.loads(raw_body)
        data = payload.get("data") or {}
        return BillingEvent(
            id=str(payload["id"])[:200],
            type=str(payload["type"])[:100],
            organization_id=uuid.UUID(str(payload["organization_id"])),
            created_at=_event_time(payload["created"]),
            plan=None if data.get("plan") is None else str(data["plan"]),
            customer_id=None if data.get("customer_id") is None else str(data["customer_id"])[:200],
            subscription_id=(
                None if data.get("subscription_id") is None else str(data["subscription_id"])[:200]
            ),
        )
    except (ValueError, KeyError, AttributeError, TypeError, OverflowError, OSError) as exc:
        raise WebhookRejectedError("malformed event") from exc
