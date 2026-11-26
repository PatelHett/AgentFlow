import datetime as dt
import uuid

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    String,
    UniqueConstraint,
    desc,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, CreatedAtMixin, IdMixin, TimestampMixin
from app.models.enums import PlanKey, sql_in


class OrganizationSubscription(IdMixin, TimestampMixin, Base):
    """The plan of one organization (exactly one row each, created lazily on first use).

    The row is also the lock that serializes quota decisions: see ``BillingRepository``.
    """

    __tablename__ = "organization_subscriptions"

    organization_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("organizations.id"))
    plan_key: Mapped[str] = mapped_column(String(30), server_default=PlanKey.FREE.value)
    provider: Mapped[str | None] = mapped_column(String(30))
    provider_customer_id: Mapped[str | None] = mapped_column(String(200))
    provider_subscription_id: Mapped[str | None] = mapped_column(String(200))
    # Event time of the newest applied subscription event: older events are ignored (ADR-017).
    last_event_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (
        UniqueConstraint("organization_id"),
        UniqueConstraint("id", "organization_id"),
        CheckConstraint(f"plan_key IN {sql_in(PlanKey)}", name="plan_key_valid"),
    )


class BillingWebhookEvent(IdMixin, CreatedAtMixin, Base):
    """Every billing webhook event that was applied (or deliberately ignored), once.

    The unique (provider, event_id) pair is what makes duplicate deliveries idempotent: the
    insert and the plan change commit in one transaction. Immutable via database triggers.
    """

    __tablename__ = "billing_webhook_events"

    organization_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("organizations.id"))
    provider: Mapped[str] = mapped_column(String(30))
    event_id: Mapped[str] = mapped_column(String(200))
    event_type: Mapped[str] = mapped_column(String(100))
    outcome: Mapped[str] = mapped_column(String(20), server_default="processed")

    __table_args__ = (
        UniqueConstraint("provider", "event_id"),
        CheckConstraint("outcome IN ('processed', 'ignored', 'stale')", name="outcome_valid"),
        Index(
            "ix_billing_webhook_events_organization_id_created_at",
            "organization_id",
            desc("created_at"),
        ),
    )
