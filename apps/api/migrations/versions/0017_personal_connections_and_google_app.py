"""Personal mailbox connections and the organization's Google app (ADR-033).

* ``organization_google_apps``: one Google OAuth app (client id, encrypted client secret, public
  base URL) per organization, configured once by an Owner or Admin.
* A connection belongs to the person who connected it (``connected_by_id``), so the uniqueness of
  an account is now per owner: two people may each connect the same mailbox.

Revision ID: 0017
Revises: 0016
"""

import sqlalchemy as sa
from alembic import op

revision = "0017"
down_revision = "0016"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "organization_google_apps",
        sa.Column("id", sa.Uuid, server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("organization_id", sa.Uuid, nullable=False),
        sa.Column("client_id", sa.String(300), nullable=False),
        sa.Column("encrypted_client_secret", sa.LargeBinary, nullable=False),
        sa.Column("encryption_key_id", sa.String(100), nullable=False),
        sa.Column("public_base_url", sa.String(500), nullable=False),
        sa.Column("updated_by_id", sa.Uuid, nullable=False),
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
        sa.PrimaryKeyConstraint("id", name="pk_organization_google_apps"),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organizations.id"],
            name="fk_organization_google_apps_organization_id_organizations",
        ),
        sa.ForeignKeyConstraint(
            ["updated_by_id"], ["users.id"], name="fk_organization_google_apps_updated_by_id_users"
        ),
        sa.UniqueConstraint("organization_id", name="uq_organization_google_apps_organization_id"),
    )
    op.execute(
        "CREATE TRIGGER trg_organization_google_apps_set_updated_at BEFORE UPDATE ON "
        "organization_google_apps FOR EACH ROW EXECUTE FUNCTION set_updated_at()"
    )
    op.drop_constraint(
        "uq_integration_connections_org_provider_account", "integration_connections", type_="unique"
    )
    op.create_unique_constraint(
        "uq_integration_connections_org_provider_account_owner",
        "integration_connections",
        ["organization_id", "provider", "external_account_id", "connected_by_id"],
    )


def downgrade() -> None:
    op.drop_constraint(
        "uq_integration_connections_org_provider_account_owner",
        "integration_connections",
        type_="unique",
    )
    op.create_unique_constraint(
        "uq_integration_connections_org_provider_account",
        "integration_connections",
        ["organization_id", "provider", "external_account_id"],
    )
    op.drop_table("organization_google_apps")
