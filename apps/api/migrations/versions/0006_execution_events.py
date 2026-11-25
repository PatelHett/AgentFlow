"""Execution events (structured logs, status changes) and trace ids (ADR-016).

Revision ID: 0006
Revises: 0003
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0006"
down_revision = "0003"
branch_labels = None
depends_on = None

LEVELS = "('debug', 'info', 'warning', 'error')"


def upgrade() -> None:
    op.add_column("workflow_executions", sa.Column("trace_id", sa.String(64), nullable=True))
    op.create_table(
        "execution_events",
        sa.Column("id", sa.Uuid, server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("seq", sa.BigInteger, sa.Identity(), nullable=False),
        sa.Column("organization_id", sa.Uuid, nullable=False),
        sa.Column("execution_id", sa.Uuid, nullable=False),
        sa.Column("node_id", sa.String(200)),
        sa.Column("attempt", sa.Integer),
        sa.Column("kind", sa.String(50), nullable=False),
        sa.Column("level", sa.String(10), server_default="info", nullable=False),
        sa.Column("message", sa.Text, nullable=False),
        sa.Column("data", postgresql.JSONB),
        sa.Column("trace_id", sa.String(64)),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("clock_timestamp()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id", name="pk_execution_events"),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organizations.id"],
            name="fk_execution_events_organization_id_organizations",
        ),
        sa.ForeignKeyConstraint(
            ["execution_id", "organization_id"],
            ["workflow_executions.id", "workflow_executions.organization_id"],
            name="fk_execution_events_execution_org",
        ),
        sa.UniqueConstraint("seq", name="uq_execution_events_seq"),
        sa.CheckConstraint(f"level IN {LEVELS}", name="ck_execution_events_level_valid"),
        sa.CheckConstraint(
            "attempt IS NULL OR attempt >= 1", name="ck_execution_events_attempt_positive"
        ),
    )
    op.create_index(
        "ix_execution_events_org_execution_seq",
        "execution_events",
        ["organization_id", "execution_id", "seq"],
    )
    # Append-only, like audit_logs (forbid_modification() comes from revision 0001).
    op.execute(
        "CREATE TRIGGER trg_execution_events_immutable BEFORE UPDATE OR DELETE "
        "ON execution_events FOR EACH ROW EXECUTE FUNCTION forbid_modification()"
    )
    op.execute(
        "CREATE TRIGGER trg_execution_events_no_truncate BEFORE TRUNCATE "
        "ON execution_events FOR EACH STATEMENT EXECUTE FUNCTION forbid_modification()"
    )


def downgrade() -> None:
    op.drop_table("execution_events")
    op.drop_column("workflow_executions", "trace_id")
