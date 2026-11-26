import datetime as dt
import uuid

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    LargeBinary,
    String,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, CreatedAtMixin, IdMixin, TimestampMixin

DEFAULT_RATE_LIMIT_PER_MINUTE = 60


class Webhook(IdMixin, TimestampMixin, Base):
    """An incoming webhook that starts one Workflow (ADR-028).

    The secret exists only as ADR-013 ciphertext (``encrypted_secret`` + key id); verification
    needs the secret itself, so a one-way hash cannot be used. During a rotation overlap the
    previous secret is kept in the ``previous_*`` columns until ``previous_valid_until``.
    """

    __tablename__ = "webhooks"

    organization_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("organizations.id"))
    workflow_id: Mapped[uuid.UUID]
    workflow_version_id: Mapped[uuid.UUID | None]  # None: the latest version at delivery time
    name: Mapped[str] = mapped_column(String(100))
    public_id: Mapped[str] = mapped_column(String(32))
    encrypted_secret: Mapped[bytes] = mapped_column(LargeBinary)
    encryption_key_id: Mapped[str] = mapped_column(String(100))
    previous_encrypted_secret: Mapped[bytes | None] = mapped_column(LargeBinary)
    previous_key_id: Mapped[str | None] = mapped_column(String(100))
    previous_valid_until: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True))
    rate_limit_per_minute: Mapped[int] = mapped_column(
        Integer, server_default=str(DEFAULT_RATE_LIMIT_PER_MINUTE)
    )
    disabled_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True))
    deleted_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True))
    created_by_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    rotated_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True))
    last_delivery_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (
        ForeignKeyConstraint(
            ["workflow_id", "organization_id"], ["workflows.id", "workflows.organization_id"]
        ),
        ForeignKeyConstraint(
            ["workflow_version_id", "workflow_id", "organization_id"],
            [
                "workflow_versions.id",
                "workflow_versions.workflow_id",
                "workflow_versions.organization_id",
            ],
            name="fk_webhooks_version_workflow_org",
        ),
        UniqueConstraint("id", "organization_id"),
        UniqueConstraint("public_id"),
        CheckConstraint("rate_limit_per_minute BETWEEN 1 AND 600", name="rate_limit_range"),
        CheckConstraint("char_length(name) BETWEEN 1 AND 100", name="name_length"),
        # The previous secret is all-or-nothing: ciphertext, key id and expiry go together.
        CheckConstraint(
            "(previous_encrypted_secret IS NULL) = (previous_key_id IS NULL) "
            "AND (previous_encrypted_secret IS NULL) = (previous_valid_until IS NULL)",
            name="previous_secret_complete",
        ),
        # Names are unique among the organization's live webhooks.
        Index(
            "uq_webhooks_live_org_name",
            "organization_id",
            "name",
            unique=True,
            postgresql_where=text("deleted_at IS NULL"),
        ),
    )


class WebhookDelivery(IdMixin, CreatedAtMixin, Base):
    """The atomic claim of one signed request, and the idempotency record (ADR-028).

    The unique ``(webhook_id, replay_key)`` insert is what makes a request processed at most once,
    even when identical requests arrive at the same instant. Only SHA-256 forms are stored: never
    the signature, the idempotency key or the body.
    """

    __tablename__ = "webhook_deliveries"

    organization_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("organizations.id"))
    webhook_id: Mapped[uuid.UUID]
    replay_key: Mapped[str] = mapped_column(String(64))
    idempotency_key_hash: Mapped[str | None] = mapped_column(String(64))
    request_hash: Mapped[str] = mapped_column(String(64))
    execution_id: Mapped[uuid.UUID | None]
    received_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True))
    expires_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True))

    __table_args__ = (
        ForeignKeyConstraint(
            ["webhook_id", "organization_id"],
            ["webhooks.id", "webhooks.organization_id"],
            name="fk_webhook_deliveries_webhook_org",
        ),
        ForeignKeyConstraint(
            ["execution_id", "organization_id"],
            ["workflow_executions.id", "workflow_executions.organization_id"],
            name="fk_webhook_deliveries_execution_org",
        ),
        UniqueConstraint("webhook_id", "replay_key"),
        UniqueConstraint("webhook_id", "idempotency_key_hash"),
        Index("ix_webhook_deliveries_expires_at", "expires_at"),
    )
