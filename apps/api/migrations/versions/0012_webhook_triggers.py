"""Webhook triggers (ADR-028): webhooks, their deliveries, and the webhook trigger type.

Revision ID: 0012
Revises: 0011

The chain is linear: 0010 -> 0011 (agents) -> 0012 (this) -> 0013 (LLM providers). The trigger-type
CHECK keeps the ``playground`` value that 0011 added.
"""

from typing import Any

import sqlalchemy as sa
from alembic import op

revision = "0012"
down_revision = "0011"
branch_labels = None
depends_on = None

TRIGGER_TYPES_BEFORE = "('manual', 'schedule', 'event', 'playground')"
TRIGGER_TYPES_AFTER = "('manual', 'schedule', 'event', 'playground', 'webhook')"
CHECK = "ck_workflow_executions_trigger_type_valid"


def _timestamp(name: str) -> sa.Column[Any]:
    return sa.Column(
        name,
        sa.DateTime(timezone=True),
        server_default=sa.text("clock_timestamp()"),
        nullable=False,
    )


def upgrade() -> None:
    op.create_table(
        "webhooks",
        sa.Column("id", sa.Uuid, server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("organization_id", sa.Uuid, nullable=False),
        sa.Column("workflow_id", sa.Uuid, nullable=False),
        sa.Column("workflow_version_id", sa.Uuid),
        sa.Column("name", sa.String(100), nullable=False),
        sa.Column("public_id", sa.String(32), nullable=False),
        sa.Column("encrypted_secret", sa.LargeBinary, nullable=False),
        sa.Column("encryption_key_id", sa.String(100), nullable=False),
        sa.Column("previous_encrypted_secret", sa.LargeBinary),
        sa.Column("previous_key_id", sa.String(100)),
        sa.Column("previous_valid_until", sa.DateTime(timezone=True)),
        sa.Column("rate_limit_per_minute", sa.Integer, server_default="60", nullable=False),
        sa.Column("disabled_at", sa.DateTime(timezone=True)),
        sa.Column("deleted_at", sa.DateTime(timezone=True)),
        sa.Column("created_by_id", sa.Uuid, nullable=False),
        sa.Column("rotated_at", sa.DateTime(timezone=True)),
        sa.Column("last_delivery_at", sa.DateTime(timezone=True)),
        _timestamp("created_at"),
        _timestamp("updated_at"),
        sa.PrimaryKeyConstraint("id", name="pk_webhooks"),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organizations.id"],
            name="fk_webhooks_organization_id_organizations",
        ),
        sa.ForeignKeyConstraint(
            ["workflow_id", "organization_id"],
            ["workflows.id", "workflows.organization_id"],
            name="fk_webhooks_workflow_id_organization_id_workflows",
        ),
        sa.ForeignKeyConstraint(
            ["workflow_version_id", "workflow_id", "organization_id"],
            [
                "workflow_versions.id",
                "workflow_versions.workflow_id",
                "workflow_versions.organization_id",
            ],
            name="fk_webhooks_version_workflow_org",
        ),
        sa.ForeignKeyConstraint(
            ["created_by_id"], ["users.id"], name="fk_webhooks_created_by_id_users"
        ),
        sa.UniqueConstraint("id", "organization_id", name="uq_webhooks_id_organization_id"),
        sa.UniqueConstraint("public_id", name="uq_webhooks_public_id"),
        sa.CheckConstraint(
            "rate_limit_per_minute BETWEEN 1 AND 600", name="ck_webhooks_rate_limit_range"
        ),
        sa.CheckConstraint("char_length(name) BETWEEN 1 AND 100", name="ck_webhooks_name_length"),
        sa.CheckConstraint(
            "(previous_encrypted_secret IS NULL) = (previous_key_id IS NULL) "
            "AND (previous_encrypted_secret IS NULL) = (previous_valid_until IS NULL)",
            name="ck_webhooks_previous_secret_complete",
        ),
    )
    op.create_index(
        "uq_webhooks_live_org_name",
        "webhooks",
        ["organization_id", "name"],
        unique=True,
        postgresql_where=sa.text("deleted_at IS NULL"),
    )
    op.execute(
        "CREATE TRIGGER trg_webhooks_set_updated_at BEFORE UPDATE ON webhooks "
        "FOR EACH ROW EXECUTE FUNCTION set_updated_at()"
    )

    op.add_column("workflow_executions", sa.Column("webhook_id", sa.Uuid))
    op.create_foreign_key(
        "fk_workflow_executions_webhook_org",
        "workflow_executions",
        "webhooks",
        ["webhook_id", "organization_id"],
        ["id", "organization_id"],
    )
    op.drop_constraint(CHECK, "workflow_executions", type_="check")
    op.create_check_constraint(
        CHECK, "workflow_executions", f"trigger_type IN {TRIGGER_TYPES_AFTER}"
    )

    op.create_table(
        "webhook_deliveries",
        sa.Column("id", sa.Uuid, server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("organization_id", sa.Uuid, nullable=False),
        sa.Column("webhook_id", sa.Uuid, nullable=False),
        sa.Column("replay_key", sa.String(64), nullable=False),
        sa.Column("idempotency_key_hash", sa.String(64)),
        sa.Column("request_hash", sa.String(64), nullable=False),
        sa.Column("execution_id", sa.Uuid),
        sa.Column("received_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        _timestamp("created_at"),
        sa.PrimaryKeyConstraint("id", name="pk_webhook_deliveries"),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organizations.id"],
            name="fk_webhook_deliveries_organization_id_organizations",
        ),
        sa.ForeignKeyConstraint(
            ["webhook_id", "organization_id"],
            ["webhooks.id", "webhooks.organization_id"],
            name="fk_webhook_deliveries_webhook_org",
        ),
        sa.ForeignKeyConstraint(
            ["execution_id", "organization_id"],
            ["workflow_executions.id", "workflow_executions.organization_id"],
            name="fk_webhook_deliveries_execution_org",
        ),
        sa.UniqueConstraint(
            "webhook_id", "replay_key", name="uq_webhook_deliveries_webhook_id_replay_key"
        ),
        sa.UniqueConstraint(
            "webhook_id",
            "idempotency_key_hash",
            name="uq_webhook_deliveries_webhook_id_idempotency_key_hash",
        ),
    )
    op.create_index("ix_webhook_deliveries_expires_at", "webhook_deliveries", ["expires_at"])


def downgrade() -> None:
    # Fails (on purpose) while webhook-started executions exist: they cannot be represented
    # without the 'webhook' trigger type, and silently deleting history is not acceptable.
    op.drop_index("ix_webhook_deliveries_expires_at", table_name="webhook_deliveries")
    op.drop_table("webhook_deliveries")
    op.drop_constraint(CHECK, "workflow_executions", type_="check")
    op.create_check_constraint(
        CHECK, "workflow_executions", f"trigger_type IN {TRIGGER_TYPES_BEFORE}"
    )
    op.drop_constraint(
        "fk_workflow_executions_webhook_org", "workflow_executions", type_="foreignkey"
    )
    op.drop_column("workflow_executions", "webhook_id")
    op.drop_table("webhooks")
