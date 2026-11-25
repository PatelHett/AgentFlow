"""Organization subscriptions and billing webhook events (ADR-017).

Revision ID: 0007
Revises: 0006
"""

from typing import Any

import sqlalchemy as sa
from alembic import op

revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None

PLAN_KEYS = "('free', 'pro')"


def _timestamp(name: str) -> sa.Column[Any]:
    return sa.Column(
        name,
        sa.DateTime(timezone=True),
        server_default=sa.text("clock_timestamp()"),
        nullable=False,
    )


def upgrade() -> None:
    op.create_table(
        "organization_subscriptions",
        sa.Column("id", sa.Uuid, server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("organization_id", sa.Uuid, nullable=False),
        sa.Column("plan_key", sa.String(30), server_default="free", nullable=False),
        sa.Column("provider", sa.String(30)),
        sa.Column("provider_customer_id", sa.String(200)),
        sa.Column("provider_subscription_id", sa.String(200)),
        _timestamp("created_at"),
        _timestamp("updated_at"),
        sa.PrimaryKeyConstraint("id", name="pk_organization_subscriptions"),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organizations.id"],
            name="fk_organization_subscriptions_organization_id_organizations",
        ),
        sa.UniqueConstraint(
            "organization_id", name="uq_organization_subscriptions_organization_id"
        ),
        sa.UniqueConstraint(
            "id", "organization_id", name="uq_organization_subscriptions_id_organization_id"
        ),
        sa.CheckConstraint(
            f"plan_key IN {PLAN_KEYS}", name="ck_organization_subscriptions_plan_key_valid"
        ),
    )
    op.execute(
        "CREATE TRIGGER trg_organization_subscriptions_set_updated_at BEFORE UPDATE "
        "ON organization_subscriptions FOR EACH ROW EXECUTE FUNCTION set_updated_at()"
    )
    # Every existing organization starts on the free plan (new ones get a row on first use).
    op.execute(
        "INSERT INTO organization_subscriptions (organization_id, plan_key) "
        "SELECT id, 'free' FROM organizations"
    )

    op.create_table(
        "billing_webhook_events",
        sa.Column("id", sa.Uuid, server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("organization_id", sa.Uuid, nullable=False),
        sa.Column("provider", sa.String(30), nullable=False),
        sa.Column("event_id", sa.String(200), nullable=False),
        sa.Column("event_type", sa.String(100), nullable=False),
        _timestamp("created_at"),
        sa.PrimaryKeyConstraint("id", name="pk_billing_webhook_events"),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organizations.id"],
            name="fk_billing_webhook_events_organization_id_organizations",
        ),
        sa.UniqueConstraint(
            "provider", "event_id", name="uq_billing_webhook_events_provider_event_id"
        ),
    )
    op.create_index(
        "ix_billing_webhook_events_organization_id_created_at",
        "billing_webhook_events",
        ["organization_id", sa.text("created_at DESC")],
    )
    # Append-only (forbid_modification() comes from revision 0001).
    op.execute(
        "CREATE TRIGGER trg_billing_webhook_events_immutable BEFORE UPDATE OR DELETE "
        "ON billing_webhook_events FOR EACH ROW EXECUTE FUNCTION forbid_modification()"
    )
    op.execute(
        "CREATE TRIGGER trg_billing_webhook_events_no_truncate BEFORE TRUNCATE "
        "ON billing_webhook_events FOR EACH STATEMENT EXECUTE FUNCTION forbid_modification()"
    )


def downgrade() -> None:
    op.drop_table("billing_webhook_events")
    op.drop_table("organization_subscriptions")
