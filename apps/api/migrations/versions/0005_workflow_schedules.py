"""Workflow schedules and scheduled-execution history (ADR-015).

Revision ID: 0005
Revises: 0003
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0005"
down_revision = "0003"
branch_labels = None
depends_on = None

MISSED_POLICIES = "('skip', 'run_one', 'catch_up')"


def upgrade() -> None:
    op.create_table(
        "workflow_schedules",
        sa.Column("id", sa.Uuid, server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("organization_id", sa.Uuid, nullable=False),
        sa.Column("workflow_id", sa.Uuid, nullable=False),
        sa.Column("workflow_version_id", sa.Uuid),
        sa.Column("name", sa.String(40), nullable=False),
        sa.Column("cron", sa.String(200), nullable=False),
        sa.Column("timezone", sa.String(64), nullable=False),
        sa.Column("enabled", sa.Boolean, server_default=sa.text("true"), nullable=False),
        sa.Column("missed_policy", sa.String(20), server_default="run_one", nullable=False),
        sa.Column("catchup_window_seconds", sa.Integer, server_default="86400", nullable=False),
        sa.Column("input", postgresql.JSONB, server_default=sa.text("'{}'::jsonb"), nullable=False),
        sa.Column("temporal_schedule_id", sa.String(255), nullable=False),
        sa.Column("created_by_id", sa.Uuid),
        sa.Column("deleted_at", sa.DateTime(timezone=True)),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("clock_timestamp()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("clock_timestamp()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id", name="pk_workflow_schedules"),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organizations.id"],
            name="fk_workflow_schedules_organization_id_organizations",
        ),
        sa.ForeignKeyConstraint(
            ["workflow_id", "organization_id"],
            ["workflows.id", "workflows.organization_id"],
            name="fk_workflow_schedules_workflow_id_organization_id_workflows",
        ),
        sa.ForeignKeyConstraint(
            ["workflow_version_id", "workflow_id", "organization_id"],
            [
                "workflow_versions.id",
                "workflow_versions.workflow_id",
                "workflow_versions.organization_id",
            ],
            name="fk_workflow_schedules_version_workflow_org",
        ),
        sa.ForeignKeyConstraint(
            ["created_by_id"], ["users.id"], name="fk_workflow_schedules_created_by_id_users"
        ),
        sa.UniqueConstraint(
            "id", "organization_id", name="uq_workflow_schedules_id_organization_id"
        ),
        sa.CheckConstraint(
            f"missed_policy IN {MISSED_POLICIES}", name="ck_workflow_schedules_missed_policy_valid"
        ),
        sa.CheckConstraint(
            "catchup_window_seconds > 0", name="ck_workflow_schedules_catchup_window_positive"
        ),
    )
    op.create_index(
        "uq_workflow_schedules_live_org_workflow_name",
        "workflow_schedules",
        ["organization_id", "workflow_id", "name"],
        unique=True,
        postgresql_where=sa.text("deleted_at IS NULL"),
    )
    op.execute(
        "CREATE TRIGGER trg_workflow_schedules_set_updated_at BEFORE UPDATE ON workflow_schedules "
        "FOR EACH ROW EXECUTE FUNCTION set_updated_at()"
    )

    op.add_column("workflow_executions", sa.Column("schedule_id", sa.Uuid))
    op.add_column("workflow_executions", sa.Column("scheduled_for", sa.DateTime(timezone=True)))
    op.create_foreign_key(
        "fk_workflow_executions_schedule_org",
        "workflow_executions",
        "workflow_schedules",
        ["schedule_id", "organization_id"],
        ["id", "organization_id"],
    )
    op.create_index(
        "ix_workflow_executions_org_schedule_created",
        "workflow_executions",
        ["organization_id", "schedule_id", sa.text("created_at DESC")],
    )


def downgrade() -> None:
    op.drop_index("ix_workflow_executions_org_schedule_created", table_name="workflow_executions")
    op.drop_constraint(
        "fk_workflow_executions_schedule_org", "workflow_executions", type_="foreignkey"
    )
    op.drop_column("workflow_executions", "scheduled_for")
    op.drop_column("workflow_executions", "schedule_id")
    op.drop_table("workflow_schedules")
