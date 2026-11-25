"""Initial AgentFlow schema.

Revision ID: 0001
Revises:
"""

from typing import Any

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None


def id_column() -> sa.Column[Any]:
    return sa.Column("id", sa.Uuid, server_default=sa.text("gen_random_uuid()"), nullable=False)


def created_at_column() -> sa.Column[Any]:
    return sa.Column(
        "created_at",
        sa.DateTime(timezone=True),
        server_default=sa.text("clock_timestamp()"),
        nullable=False,
    )


def timestamps() -> list[sa.Column[Any]]:
    updated_at = sa.Column(
        "updated_at",
        sa.DateTime(timezone=True),
        server_default=sa.text("clock_timestamp()"),
        nullable=False,
    )
    return [created_at_column(), updated_at]


def organization_fk(table: str) -> sa.ForeignKeyConstraint:
    return sa.ForeignKeyConstraint(
        ["organization_id"], ["organizations.id"], name=f"fk_{table}_organization_id_organizations"
    )


def add_updated_at_trigger(table: str) -> None:
    op.execute(
        f"CREATE TRIGGER trg_{table}_set_updated_at BEFORE UPDATE ON {table} "
        "FOR EACH ROW EXECUTE FUNCTION set_updated_at()"
    )


def make_immutable(table: str) -> None:
    """Reject UPDATE, DELETE and TRUNCATE at the database level."""
    op.execute(
        f"CREATE TRIGGER trg_{table}_immutable BEFORE UPDATE OR DELETE ON {table} "
        "FOR EACH ROW EXECUTE FUNCTION forbid_modification()"
    )
    op.execute(
        f"CREATE TRIGGER trg_{table}_no_truncate BEFORE TRUNCATE ON {table} "
        "FOR EACH STATEMENT EXECUTE FUNCTION forbid_modification()"
    )


ROLES = "('owner', 'admin', 'editor', 'viewer')"
EXECUTION_STATUSES = (
    "('PENDING', 'RUNNING', 'WAITING_APPROVAL', 'COMPLETED', 'FAILED', 'CANCELLED')"
)
STEP_STATUSES = (
    "('PENDING', 'RUNNING', 'WAITING_APPROVAL', 'COMPLETED', 'FAILED', 'SKIPPED', 'CANCELLED')"
)
TRIGGER_TYPES = "('manual', 'schedule', 'event')"


def upgrade() -> None:
    op.execute(
        """
        CREATE FUNCTION set_updated_at() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            NEW.updated_at = clock_timestamp();
            RETURN NEW;
        END $$
        """
    )
    op.execute(
        """
        CREATE FUNCTION forbid_modification() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            RAISE EXCEPTION '% is immutable: % is not allowed', TG_TABLE_NAME, TG_OP
                USING ERRCODE = 'restrict_violation';
        END $$
        """
    )

    op.create_table(
        "users",
        id_column(),
        sa.Column("email", sa.String(320), nullable=False),
        sa.Column("display_name", sa.String(200), nullable=False),
        *timestamps(),
        sa.PrimaryKeyConstraint("id", name="pk_users"),
    )
    op.create_index("uq_users_email_lower", "users", [sa.text("lower(email)")], unique=True)

    op.create_table(
        "organizations",
        id_column(),
        sa.Column("name", sa.String(200), nullable=False),
        sa.Column("slug", sa.String(100), nullable=False),
        *timestamps(),
        sa.PrimaryKeyConstraint("id", name="pk_organizations"),
        sa.UniqueConstraint("slug", name="uq_organizations_slug"),
    )

    op.create_table(
        "organization_members",
        id_column(),
        sa.Column("organization_id", sa.Uuid, nullable=False),
        sa.Column("user_id", sa.Uuid, nullable=False),
        sa.Column("role", sa.String(20), nullable=False),
        *timestamps(),
        sa.PrimaryKeyConstraint("id", name="pk_organization_members"),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organizations.id"],
            name="fk_organization_members_organization_id_organizations",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name="fk_organization_members_user_id_users"
        ),
        sa.UniqueConstraint(
            "organization_id", "user_id", name="uq_organization_members_organization_id_user_id"
        ),
        sa.CheckConstraint(f"role IN {ROLES}", name="ck_organization_members_role_valid"),
    )
    op.create_index("ix_organization_members_user_id", "organization_members", ["user_id"])

    op.create_table(
        "projects",
        id_column(),
        sa.Column("organization_id", sa.Uuid, nullable=False),
        sa.Column("name", sa.String(200), nullable=False),
        sa.Column("description", sa.Text),
        *timestamps(),
        sa.PrimaryKeyConstraint("id", name="pk_projects"),
        organization_fk("projects"),
        sa.UniqueConstraint("organization_id", "name", name="uq_projects_organization_id_name"),
        sa.UniqueConstraint("id", "organization_id", name="uq_projects_id_organization_id"),
    )

    op.create_table(
        "workflows",
        id_column(),
        sa.Column("organization_id", sa.Uuid, nullable=False),
        sa.Column("project_id", sa.Uuid, nullable=False),
        sa.Column("name", sa.String(200), nullable=False),
        sa.Column("description", sa.Text),
        sa.Column("created_by_id", sa.Uuid),
        sa.Column("archived_at", sa.DateTime(timezone=True)),
        *timestamps(),
        sa.PrimaryKeyConstraint("id", name="pk_workflows"),
        organization_fk("workflows"),
        sa.ForeignKeyConstraint(
            ["project_id", "organization_id"],
            ["projects.id", "projects.organization_id"],
            name="fk_workflows_project_id_organization_id_projects",
        ),
        sa.ForeignKeyConstraint(
            ["created_by_id"], ["users.id"], name="fk_workflows_created_by_id_users"
        ),
        sa.UniqueConstraint("project_id", "name", name="uq_workflows_project_id_name"),
        sa.UniqueConstraint("id", "organization_id", name="uq_workflows_id_organization_id"),
    )

    op.create_table(
        "workflow_versions",
        id_column(),
        sa.Column("organization_id", sa.Uuid, nullable=False),
        sa.Column("workflow_id", sa.Uuid, nullable=False),
        sa.Column("version_number", sa.Integer, nullable=False),
        sa.Column("definition", postgresql.JSONB, nullable=False),
        sa.Column("created_by_id", sa.Uuid),
        created_at_column(),
        sa.PrimaryKeyConstraint("id", name="pk_workflow_versions"),
        organization_fk("workflow_versions"),
        sa.ForeignKeyConstraint(
            ["workflow_id", "organization_id"],
            ["workflows.id", "workflows.organization_id"],
            name="fk_workflow_versions_workflow_id_organization_id_workflows",
        ),
        sa.ForeignKeyConstraint(
            ["created_by_id"], ["users.id"], name="fk_workflow_versions_created_by_id_users"
        ),
        sa.UniqueConstraint(
            "workflow_id", "version_number", name="uq_workflow_versions_workflow_id_version_number"
        ),
        sa.UniqueConstraint(
            "id",
            "workflow_id",
            "organization_id",
            name="uq_workflow_versions_id_workflow_id_organization_id",
        ),
        sa.CheckConstraint(
            "version_number >= 1", name="ck_workflow_versions_version_number_positive"
        ),
    )
    make_immutable("workflow_versions")

    op.create_table(
        "workflow_executions",
        id_column(),
        sa.Column("organization_id", sa.Uuid, nullable=False),
        sa.Column("workflow_id", sa.Uuid, nullable=False),
        sa.Column("workflow_version_id", sa.Uuid, nullable=False),
        sa.Column("trigger_type", sa.String(20), nullable=False),
        sa.Column("temporal_workflow_id", sa.String(255), nullable=False),
        sa.Column("temporal_run_id", sa.String(255)),
        sa.Column("status", sa.String(20), server_default="PENDING", nullable=False),
        sa.Column("input", postgresql.JSONB),
        sa.Column("output", postgresql.JSONB),
        sa.Column("error", postgresql.JSONB),
        sa.Column("started_at", sa.DateTime(timezone=True)),
        sa.Column("finished_at", sa.DateTime(timezone=True)),
        sa.Column("created_by_id", sa.Uuid),
        *timestamps(),
        sa.PrimaryKeyConstraint("id", name="pk_workflow_executions"),
        organization_fk("workflow_executions"),
        sa.ForeignKeyConstraint(
            ["workflow_id", "organization_id"],
            ["workflows.id", "workflows.organization_id"],
            name="fk_workflow_executions_workflow_id_organization_id_workflows",
        ),
        sa.ForeignKeyConstraint(
            ["workflow_version_id", "workflow_id", "organization_id"],
            [
                "workflow_versions.id",
                "workflow_versions.workflow_id",
                "workflow_versions.organization_id",
            ],
            name="fk_workflow_executions_version_workflow_org",
        ),
        sa.ForeignKeyConstraint(
            ["created_by_id"], ["users.id"], name="fk_workflow_executions_created_by_id_users"
        ),
        sa.UniqueConstraint(
            "organization_id",
            "temporal_workflow_id",
            name="uq_workflow_executions_organization_id_temporal_workflow_id",
        ),
        sa.UniqueConstraint(
            "id", "organization_id", name="uq_workflow_executions_id_organization_id"
        ),
        sa.CheckConstraint(
            f"status IN {EXECUTION_STATUSES}", name="ck_workflow_executions_status_valid"
        ),
        sa.CheckConstraint(
            f"trigger_type IN {TRIGGER_TYPES}", name="ck_workflow_executions_trigger_type_valid"
        ),
        sa.CheckConstraint(
            "finished_at IS NULL OR (started_at IS NOT NULL AND finished_at >= started_at)",
            name="ck_workflow_executions_finished_after_started",
        ),
    )
    op.create_index(
        "ix_workflow_executions_org_workflow_created",
        "workflow_executions",
        ["organization_id", "workflow_id", sa.text("created_at DESC")],
    )
    op.create_index(
        "ix_workflow_executions_organization_id_status",
        "workflow_executions",
        ["organization_id", "status"],
    )

    op.create_table(
        "execution_steps",
        id_column(),
        sa.Column("organization_id", sa.Uuid, nullable=False),
        sa.Column("execution_id", sa.Uuid, nullable=False),
        sa.Column("node_id", sa.String(200), nullable=False),
        sa.Column("attempt", sa.Integer, server_default="1", nullable=False),
        sa.Column("status", sa.String(20), server_default="PENDING", nullable=False),
        sa.Column("input", postgresql.JSONB),
        sa.Column("output", postgresql.JSONB),
        sa.Column("error", postgresql.JSONB),
        sa.Column("details", postgresql.JSONB),
        sa.Column("started_at", sa.DateTime(timezone=True)),
        sa.Column("finished_at", sa.DateTime(timezone=True)),
        *timestamps(),
        sa.PrimaryKeyConstraint("id", name="pk_execution_steps"),
        organization_fk("execution_steps"),
        sa.ForeignKeyConstraint(
            ["execution_id", "organization_id"],
            ["workflow_executions.id", "workflow_executions.organization_id"],
            name="fk_execution_steps_execution_org",
        ),
        sa.UniqueConstraint(
            "execution_id",
            "node_id",
            "attempt",
            name="uq_execution_steps_execution_id_node_id_attempt",
        ),
        sa.CheckConstraint("attempt >= 1", name="ck_execution_steps_attempt_positive"),
        sa.CheckConstraint(f"status IN {STEP_STATUSES}", name="ck_execution_steps_status_valid"),
        sa.CheckConstraint(
            "finished_at IS NULL OR (started_at IS NOT NULL AND finished_at >= started_at)",
            name="ck_execution_steps_finished_after_started",
        ),
    )

    op.create_table(
        "agent_definitions",
        id_column(),
        sa.Column("organization_id", sa.Uuid, nullable=False),
        sa.Column("name", sa.String(200), nullable=False),
        sa.Column("description", sa.Text),
        sa.Column("config", postgresql.JSONB, nullable=False),
        sa.Column("created_by_id", sa.Uuid),
        *timestamps(),
        sa.PrimaryKeyConstraint("id", name="pk_agent_definitions"),
        organization_fk("agent_definitions"),
        sa.ForeignKeyConstraint(
            ["created_by_id"], ["users.id"], name="fk_agent_definitions_created_by_id_users"
        ),
        sa.UniqueConstraint(
            "organization_id", "name", name="uq_agent_definitions_organization_id_name"
        ),
        sa.UniqueConstraint(
            "id", "organization_id", name="uq_agent_definitions_id_organization_id"
        ),
    )

    op.create_table(
        "integration_connections",
        id_column(),
        sa.Column("organization_id", sa.Uuid, nullable=False),
        sa.Column("connected_by_id", sa.Uuid, nullable=False),
        sa.Column("provider", sa.String(50), nullable=False),
        sa.Column("external_account_id", sa.String(320), nullable=False),
        sa.Column("status", sa.String(20), server_default="active", nullable=False),
        sa.Column(
            "scopes", postgresql.JSONB, server_default=sa.text("'[]'::jsonb"), nullable=False
        ),
        sa.Column("encrypted_credentials", sa.LargeBinary, nullable=False),
        sa.Column("encryption_key_id", sa.String(100), nullable=False),
        sa.Column("details", postgresql.JSONB),
        sa.Column("last_checked_at", sa.DateTime(timezone=True)),
        *timestamps(),
        sa.PrimaryKeyConstraint("id", name="pk_integration_connections"),
        organization_fk("integration_connections"),
        sa.ForeignKeyConstraint(
            ["connected_by_id"],
            ["users.id"],
            name="fk_integration_connections_connected_by_id_users",
        ),
        sa.UniqueConstraint(
            "organization_id",
            "provider",
            "external_account_id",
            name="uq_integration_connections_org_provider_account",
        ),
        sa.UniqueConstraint(
            "id", "organization_id", name="uq_integration_connections_id_organization_id"
        ),
        sa.CheckConstraint(
            "status IN ('active', 'expired', 'revoked', 'error')",
            name="ck_integration_connections_status_valid",
        ),
    )

    op.create_table(
        "approval_requests",
        id_column(),
        sa.Column("organization_id", sa.Uuid, nullable=False),
        sa.Column("execution_id", sa.Uuid, nullable=False),
        sa.Column("node_id", sa.String(200), nullable=False),
        sa.Column("status", sa.String(20), server_default="pending", nullable=False),
        sa.Column("requested_action", postgresql.JSONB, nullable=False),
        sa.Column("context", postgresql.JSONB),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("decided_by_id", sa.Uuid),
        sa.Column("decided_at", sa.DateTime(timezone=True)),
        sa.Column("decision_comment", sa.Text),
        *timestamps(),
        sa.PrimaryKeyConstraint("id", name="pk_approval_requests"),
        organization_fk("approval_requests"),
        sa.ForeignKeyConstraint(
            ["execution_id", "organization_id"],
            ["workflow_executions.id", "workflow_executions.organization_id"],
            name="fk_approval_requests_execution_org",
        ),
        sa.ForeignKeyConstraint(
            ["decided_by_id"], ["users.id"], name="fk_approval_requests_decided_by_id_users"
        ),
        sa.CheckConstraint(
            "status IN ('pending', 'approved', 'rejected', 'expired')",
            name="ck_approval_requests_status_valid",
        ),
        sa.CheckConstraint(
            "(status = 'pending' AND decided_at IS NULL AND decided_by_id IS NULL)"
            " OR (status IN ('approved', 'rejected')"
            "     AND decided_at IS NOT NULL AND decided_by_id IS NOT NULL)"
            " OR (status = 'expired' AND decided_at IS NOT NULL AND decided_by_id IS NULL)",
            name="ck_approval_requests_valid_decision",
        ),
    )
    op.create_index(
        "uq_approval_requests_pending_execution_node",
        "approval_requests",
        ["execution_id", "node_id"],
        unique=True,
        postgresql_where=sa.text("status = 'pending'"),
    )
    op.create_index(
        "ix_approval_requests_pending_expiry",
        "approval_requests",
        ["organization_id", "expires_at"],
        postgresql_where=sa.text("status = 'pending'"),
    )

    op.create_table(
        "audit_logs",
        id_column(),
        sa.Column("organization_id", sa.Uuid, nullable=False),
        sa.Column("actor_user_id", sa.Uuid),
        sa.Column("actor_type", sa.String(20), nullable=False),
        sa.Column("action", sa.String(100), nullable=False),
        sa.Column("resource_type", sa.String(100), nullable=False),
        sa.Column("resource_id", sa.Uuid),
        sa.Column("details", postgresql.JSONB),
        created_at_column(),
        sa.PrimaryKeyConstraint("id", name="pk_audit_logs"),
        organization_fk("audit_logs"),
        sa.ForeignKeyConstraint(
            ["actor_user_id"], ["users.id"], name="fk_audit_logs_actor_user_id_users"
        ),
        sa.CheckConstraint(
            "actor_type IN ('user', 'system', 'agent')", name="ck_audit_logs_actor_type_valid"
        ),
    )
    op.create_index(
        "ix_audit_logs_organization_id_created_at",
        "audit_logs",
        ["organization_id", sa.text("created_at DESC")],
    )
    op.create_index(
        "ix_audit_logs_organization_id_resource_type_resource_id",
        "audit_logs",
        ["organization_id", "resource_type", "resource_id"],
    )
    make_immutable("audit_logs")

    for table in (
        "users",
        "organizations",
        "organization_members",
        "projects",
        "workflows",
        "workflow_executions",
        "execution_steps",
        "agent_definitions",
        "integration_connections",
        "approval_requests",
    ):
        add_updated_at_trigger(table)


def downgrade() -> None:
    op.drop_table("audit_logs")
    op.drop_table("approval_requests")
    op.drop_table("integration_connections")
    op.drop_table("agent_definitions")
    op.drop_table("execution_steps")
    op.drop_table("workflow_executions")
    op.drop_table("workflow_versions")
    op.drop_table("workflows")
    op.drop_table("projects")
    op.drop_table("organization_members")
    op.drop_table("organizations")
    op.drop_table("users")
    op.execute("DROP FUNCTION forbid_modification()")
    op.execute("DROP FUNCTION set_updated_at()")
