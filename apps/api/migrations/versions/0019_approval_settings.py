"""Organization approval settings: ``owners_may_self_approve`` (default off).

Off keeps separation of duties as before: the requester of an approval does not decide it while
another Owner or Admin could. On lets an Owner or Admin approve a run they started; the decision's
audit record notes ``self_approved``.

Revision ID: 0019
Revises: 0018
"""

import sqlalchemy as sa
from alembic import op

revision = "0019"
down_revision = "0018"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "organization_approval_settings",
        sa.Column("organization_id", sa.Uuid, nullable=False),
        sa.Column(
            "owners_may_self_approve", sa.Boolean, server_default=sa.text("false"), nullable=False
        ),
        sa.Column("updated_by_id", sa.Uuid),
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
        sa.PrimaryKeyConstraint("organization_id", name="pk_organization_approval_settings"),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organizations.id"],
            name="fk_organization_approval_settings_organization_id_organizations",
        ),
        sa.ForeignKeyConstraint(
            ["updated_by_id"],
            ["users.id"],
            name="fk_organization_approval_settings_updated_by_id_users",
        ),
    )
    op.execute(
        "CREATE TRIGGER trg_organization_approval_settings_set_updated_at BEFORE UPDATE ON "
        "organization_approval_settings FOR EACH ROW EXECUTE FUNCTION set_updated_at()"
    )


def downgrade() -> None:
    op.drop_table("organization_approval_settings")
