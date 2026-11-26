"""Stream connections and event retention (ADR-016); webhook event time and outcome (ADR-017).

Revision ID: 0010
Revises: 0009_rotated_refresh_tokens
"""

from typing import Any

import sqlalchemy as sa
from alembic import op

revision = "0010"
down_revision = "0009_rotated_refresh_tokens"
branch_labels = None
depends_on = None


def _timestamp(name: str) -> sa.Column[Any]:
    return sa.Column(
        name,
        sa.DateTime(timezone=True),
        server_default=sa.text("clock_timestamp()"),
        nullable=False,
    )


def upgrade() -> None:
    op.create_table(
        "execution_stream_connections",
        sa.Column("id", sa.Uuid, server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("organization_id", sa.Uuid, nullable=False),
        sa.Column("user_id", sa.Uuid, nullable=False),
        sa.Column("execution_id", sa.Uuid, nullable=False),
        sa.Column("jti", sa.String(64)),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("closed_at", sa.DateTime(timezone=True)),
        _timestamp("created_at"),
        sa.PrimaryKeyConstraint("id", name="pk_execution_stream_connections"),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organizations.id"],
            name="fk_execution_stream_connections_organization_id_organizations",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name="fk_execution_stream_connections_user_id_users"
        ),
        sa.UniqueConstraint("jti", name="uq_execution_stream_connections_jti"),
    )
    op.create_index(
        "ix_execution_stream_connections_organization_id_user_id",
        "execution_stream_connections",
        ["organization_id", "user_id"],
    )
    # Webhook ordering: the event time of the newest applied subscription event, and what happened
    # to every recorded event (billing_webhook_events itself is immutable, so it is set on insert).
    op.add_column(
        "organization_subscriptions",
        sa.Column("last_event_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "billing_webhook_events",
        sa.Column("outcome", sa.String(20), server_default="processed", nullable=False),
    )
    op.create_check_constraint(
        "ck_billing_webhook_events_outcome_valid",
        "billing_webhook_events",
        "outcome IN ('processed', 'ignored', 'stale')",
    )
    # execution_events stays append-only, except that the retention purge (a transaction that sets
    # agentflow.purge_execution_events = 'on') may delete rows. UPDATE and TRUNCATE stay refused.
    op.execute("DROP TRIGGER trg_execution_events_immutable ON execution_events")
    op.execute(
        """
        CREATE FUNCTION execution_events_guard() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            IF TG_OP = 'DELETE'
               AND current_setting('agentflow.purge_execution_events', true) = 'on' THEN
                RETURN OLD;
            END IF;
            RAISE EXCEPTION '% is immutable: % is not allowed', TG_TABLE_NAME, TG_OP
                USING ERRCODE = 'restrict_violation';
        END $$
        """
    )
    op.execute(
        "CREATE TRIGGER trg_execution_events_immutable BEFORE UPDATE OR DELETE "
        "ON execution_events FOR EACH ROW EXECUTE FUNCTION execution_events_guard()"
    )


def downgrade() -> None:
    op.drop_column("billing_webhook_events", "outcome")
    op.drop_column("organization_subscriptions", "last_event_at")
    op.execute("DROP TRIGGER trg_execution_events_immutable ON execution_events")
    op.execute("DROP FUNCTION execution_events_guard()")
    op.execute(
        "CREATE TRIGGER trg_execution_events_immutable BEFORE UPDATE OR DELETE "
        "ON execution_events FOR EACH ROW EXECUTE FUNCTION forbid_modification()"
    )
    op.drop_table("execution_stream_connections")
