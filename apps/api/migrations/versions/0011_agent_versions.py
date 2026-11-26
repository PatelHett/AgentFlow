"""Agent configuration and versioning (ADR-020).

``agent_definitions.config`` becomes the one editable Draft and gains ``revision`` (optimistic
concurrency) and ``status`` (``active`` / ``archived``). ``agent_versions`` holds the immutable,
numbered snapshots published from it. The Playground (running the Draft with no Workflow) needs a
``playground`` execution type: a ``workflow_executions`` row then has an ``agent_id`` and no
workflow or workflow version, and every other row keeps both.

No data is dropped and nothing is backfilled: no existing agent was ever referenced.

Revision ID: 0011
Revises: 0010
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0011"
down_revision = "0010"
branch_labels = None
depends_on = None

OLD_TRIGGER_TYPES = "('manual', 'schedule', 'event')"
NEW_TRIGGER_TYPES = "('manual', 'schedule', 'event', 'playground')"
PLAYGROUND_SHAPE = (
    "(trigger_type = 'playground' AND workflow_id IS NULL AND workflow_version_id IS NULL "
    "AND agent_id IS NOT NULL) OR (trigger_type <> 'playground' AND workflow_id IS NOT NULL "
    "AND workflow_version_id IS NOT NULL AND agent_id IS NULL)"
)


def upgrade() -> None:
    op.add_column(
        "agent_definitions",
        sa.Column("revision", sa.Integer, nullable=False, server_default="1"),
    )
    op.add_column(
        "agent_definitions",
        sa.Column("status", sa.String(20), nullable=False, server_default="active"),
    )
    op.create_check_constraint(
        "ck_agent_definitions_status_valid", "agent_definitions", "status IN ('active', 'archived')"
    )
    op.create_check_constraint(
        "ck_agent_definitions_revision_positive", "agent_definitions", "revision >= 1"
    )

    op.create_table(
        "agent_versions",
        sa.Column("id", sa.Uuid, server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("organization_id", sa.Uuid, nullable=False),
        sa.Column("agent_id", sa.Uuid, nullable=False),
        sa.Column("version", sa.Integer, nullable=False),
        sa.Column("config", postgresql.JSONB, nullable=False),
        sa.Column("published_by_id", sa.Uuid),
        sa.Column("change_note", sa.String(500)),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("clock_timestamp()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id", name="pk_agent_versions"),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organizations.id"],
            name="fk_agent_versions_organization_id_organizations",
        ),
        sa.ForeignKeyConstraint(
            ["agent_id", "organization_id"],
            ["agent_definitions.id", "agent_definitions.organization_id"],
            name="fk_agent_versions_agent_id_organization_id_agent_definitions",
        ),
        sa.ForeignKeyConstraint(
            ["published_by_id"], ["users.id"], name="fk_agent_versions_published_by_id_users"
        ),
        sa.UniqueConstraint("agent_id", "version", name="uq_agent_versions_agent_id_version"),
        sa.UniqueConstraint("id", "organization_id", name="uq_agent_versions_id_organization_id"),
        sa.CheckConstraint("version >= 1", name="ck_agent_versions_version_positive"),
    )
    op.execute(
        "CREATE TRIGGER trg_agent_versions_immutable BEFORE UPDATE OR DELETE ON agent_versions "
        "FOR EACH ROW EXECUTE FUNCTION forbid_modification()"
    )
    op.execute(
        "CREATE TRIGGER trg_agent_versions_no_truncate BEFORE TRUNCATE ON agent_versions "
        "FOR EACH STATEMENT EXECUTE FUNCTION forbid_modification()"
    )

    op.alter_column("workflow_executions", "workflow_id", nullable=True)
    op.alter_column("workflow_executions", "workflow_version_id", nullable=True)
    op.add_column("workflow_executions", sa.Column("agent_id", sa.Uuid, nullable=True))
    op.create_foreign_key(
        "fk_workflow_executions_agent_org",
        "workflow_executions",
        "agent_definitions",
        ["agent_id", "organization_id"],
        ["id", "organization_id"],
    )
    op.drop_constraint(
        "ck_workflow_executions_trigger_type_valid", "workflow_executions", type_="check"
    )
    op.create_check_constraint(
        "ck_workflow_executions_trigger_type_valid",
        "workflow_executions",
        f"trigger_type IN {NEW_TRIGGER_TYPES}",
    )
    op.create_check_constraint(
        "ck_workflow_executions_playground_shape", "workflow_executions", PLAYGROUND_SHAPE
    )


def downgrade() -> None:
    # Execution history is append-only (events are immutable): playground runs are never deleted,
    # so a database that holds any cannot go back to a schema that has no such execution type.
    if (
        op.get_bind()
        .execute(
            sa.text("SELECT 1 FROM workflow_executions WHERE trigger_type = 'playground' LIMIT 1")
        )
        .first()
    ):
        raise RuntimeError(
            "cannot downgrade 0011: playground executions exist (history is immutable)"
        )
    op.drop_constraint(
        "ck_workflow_executions_playground_shape", "workflow_executions", type_="check"
    )
    op.drop_constraint(
        "ck_workflow_executions_trigger_type_valid", "workflow_executions", type_="check"
    )
    op.create_check_constraint(
        "ck_workflow_executions_trigger_type_valid",
        "workflow_executions",
        f"trigger_type IN {OLD_TRIGGER_TYPES}",
    )
    op.drop_constraint(
        "fk_workflow_executions_agent_org", "workflow_executions", type_="foreignkey"
    )
    op.drop_column("workflow_executions", "agent_id")
    op.alter_column("workflow_executions", "workflow_version_id", nullable=False)
    op.alter_column("workflow_executions", "workflow_id", nullable=False)

    op.execute("DROP TRIGGER trg_agent_versions_no_truncate ON agent_versions")
    op.execute("DROP TRIGGER trg_agent_versions_immutable ON agent_versions")
    op.drop_table("agent_versions")

    op.drop_constraint("ck_agent_definitions_revision_positive", "agent_definitions", type_="check")
    op.drop_constraint("ck_agent_definitions_status_valid", "agent_definitions", type_="check")
    op.drop_column("agent_definitions", "status")
    op.drop_column("agent_definitions", "revision")
