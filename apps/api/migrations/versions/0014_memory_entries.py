"""Memory architecture (ADR-026): keyed notes for Agents and the organization's memory setting.

Revision ID: 0014
Revises: 0013
"""

from typing import Any

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0014"
down_revision = "0013"
branch_labels = None
depends_on = None

NAME_CHARS = "^[A-Za-z0-9._:/-]+$"


def _timestamps() -> list[sa.Column[Any]]:
    return [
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
    ]


def upgrade() -> None:
    op.create_table(
        "organization_memory_settings",
        sa.Column("organization_id", sa.Uuid, nullable=False),
        sa.Column("memory_enabled", sa.Boolean, server_default=sa.text("false"), nullable=False),
        sa.Column("retention_days", sa.Integer, server_default=sa.text("90"), nullable=False),
        sa.Column("updated_by_id", sa.Uuid),
        *_timestamps(),
        sa.PrimaryKeyConstraint("organization_id", name="pk_organization_memory_settings"),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organizations.id"],
            name="fk_organization_memory_settings_organization_id_organizations",
        ),
        sa.ForeignKeyConstraint(
            ["updated_by_id"],
            ["users.id"],
            name="fk_organization_memory_settings_updated_by_id_users",
        ),
        sa.CheckConstraint(
            "retention_days BETWEEN 1 AND 365",
            name="ck_organization_memory_settings_retention_days_valid",
        ),
    )
    op.execute(
        "CREATE TRIGGER trg_organization_memory_settings_set_updated_at BEFORE UPDATE ON "
        "organization_memory_settings FOR EACH ROW EXECUTE FUNCTION set_updated_at()"
    )

    op.create_table(
        "memory_entries",
        sa.Column("id", sa.Uuid, server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("organization_id", sa.Uuid, nullable=False),
        sa.Column("scope", sa.String(20), nullable=False),
        sa.Column("user_id", sa.Uuid),
        sa.Column("execution_id", sa.Uuid),
        sa.Column("namespace", sa.String(64), nullable=False),
        sa.Column("key", sa.String(128), nullable=False),
        sa.Column("value", sa.Text, nullable=False),
        sa.Column("provenance", postgresql.JSONB, nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True)),
        *_timestamps(),
        sa.PrimaryKeyConstraint("id", name="pk_memory_entries"),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organizations.id"],
            name="fk_memory_entries_organization_id_organizations",
        ),
        # Removing a member removes their user-scoped entries (ADR-026 Deletion).
        sa.ForeignKeyConstraint(
            ["organization_id", "user_id"],
            ["organization_members.organization_id", "organization_members.user_id"],
            name="fk_memory_entries_user_org",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["execution_id", "organization_id"],
            ["workflow_executions.id", "workflow_executions.organization_id"],
            name="fk_memory_entries_execution_org",
            ondelete="CASCADE",
        ),
        sa.UniqueConstraint("id", "organization_id", name="uq_memory_entries_id_organization_id"),
        sa.CheckConstraint("scope IN ('session', 'persistent')", name="ck_memory_entries_scope"),
        sa.CheckConstraint(
            "(scope = 'session' AND execution_id IS NOT NULL AND user_id IS NULL) "
            "OR (scope = 'persistent' AND execution_id IS NULL AND expires_at IS NOT NULL)",
            name="ck_memory_entries_scope_shape",
        ),
        sa.CheckConstraint(
            f"char_length(namespace) BETWEEN 1 AND 64 AND namespace ~ '{NAME_CHARS}'",
            name="ck_memory_entries_namespace_valid",
        ),
        sa.CheckConstraint(
            f"char_length(key) BETWEEN 1 AND 128 AND key ~ '{NAME_CHARS}'",
            name="ck_memory_entries_key_valid",
        ),
        sa.CheckConstraint(
            "octet_length(value) BETWEEN 1 AND 8192", name="ck_memory_entries_value_size"
        ),
    )
    op.create_index(
        "uq_memory_entries_session_key",
        "memory_entries",
        ["organization_id", "execution_id", "namespace", "key"],
        unique=True,
        postgresql_where=sa.text("scope = 'session'"),
    )
    op.create_index(
        "uq_memory_entries_persistent_user_key",
        "memory_entries",
        ["organization_id", "user_id", "namespace", "key"],
        unique=True,
        postgresql_where=sa.text("scope = 'persistent' AND user_id IS NOT NULL"),
    )
    op.create_index(
        "uq_memory_entries_persistent_org_key",
        "memory_entries",
        ["organization_id", "namespace", "key"],
        unique=True,
        postgresql_where=sa.text("scope = 'persistent' AND user_id IS NULL"),
    )
    op.create_index(
        "ix_memory_entries_organization_id_expires_at",
        "memory_entries",
        ["organization_id", "expires_at"],
    )
    op.create_index("ix_memory_entries_execution_id", "memory_entries", ["execution_id"])
    op.execute(
        "CREATE TRIGGER trg_memory_entries_set_updated_at BEFORE UPDATE ON "
        "memory_entries FOR EACH ROW EXECUTE FUNCTION set_updated_at()"
    )


def downgrade() -> None:
    op.drop_table("memory_entries")
    op.drop_table("organization_memory_settings")
