"""Tool registry: organization-level grants and idempotency records (ADR-012).

Revision ID: 0004
Revises: 0003
"""

import sqlalchemy as sa
from alembic import op

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None


def _timestamp(name: str) -> sa.Column:  # type: ignore[type-arg]
    return sa.Column(
        name,
        sa.DateTime(timezone=True),
        server_default=sa.text("clock_timestamp()"),
        nullable=False,
    )


def upgrade() -> None:
    op.create_table(
        "organization_tool_grants",
        sa.Column("id", sa.Uuid, server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("organization_id", sa.Uuid, nullable=False),
        sa.Column("tool_name", sa.String(100), nullable=False),
        sa.Column("granted_by_id", sa.Uuid, nullable=False),
        _timestamp("created_at"),
        _timestamp("updated_at"),
        sa.PrimaryKeyConstraint("id", name="pk_organization_tool_grants"),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organizations.id"],
            name="fk_organization_tool_grants_organization_id_organizations",
        ),
        sa.ForeignKeyConstraint(
            ["granted_by_id"],
            ["users.id"],
            name="fk_organization_tool_grants_granted_by_id_users",
        ),
        sa.UniqueConstraint(
            "organization_id",
            "tool_name",
            name="uq_organization_tool_grants_organization_id_tool_name",
        ),
        sa.UniqueConstraint(
            "id", "organization_id", name="uq_organization_tool_grants_id_organization_id"
        ),
    )
    op.execute(
        "CREATE TRIGGER trg_organization_tool_grants_set_updated_at "
        "BEFORE UPDATE ON organization_tool_grants "
        "FOR EACH ROW EXECUTE FUNCTION set_updated_at()"
    )
    op.create_table(
        "tool_idempotency_records",
        sa.Column("id", sa.Uuid, server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("organization_id", sa.Uuid, nullable=False),
        sa.Column("tool_name", sa.String(100), nullable=False),
        sa.Column("idempotency_key", sa.String(200), nullable=False),
        sa.Column("request_hash", sa.String(64), nullable=False),
        sa.Column("result", sa.dialects.postgresql.JSONB, nullable=False),
        _timestamp("created_at"),
        sa.PrimaryKeyConstraint("id", name="pk_tool_idempotency_records"),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organizations.id"],
            name="fk_tool_idempotency_records_organization_id_organizations",
        ),
        sa.UniqueConstraint(
            "organization_id",
            "tool_name",
            "idempotency_key",
            name="uq_tool_idempotency_org_tool_key",
        ),
    )


def downgrade() -> None:
    op.drop_table("tool_idempotency_records")
    op.drop_table("organization_tool_grants")
