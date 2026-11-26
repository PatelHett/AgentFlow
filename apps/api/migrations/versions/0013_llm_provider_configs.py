"""Organization-level LLM provider settings (ADR-023).

Revision ID: 0013
Revises: 0010
"""

import sqlalchemy as sa
from alembic import op

revision = "0013"
down_revision = "0010"
branch_labels = None
depends_on = None

TYPES = "('openai_compatible', 'openai', 'ollama', 'mock')"


def upgrade() -> None:
    op.create_table(
        "llm_provider_configs",
        sa.Column("id", sa.Uuid, server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("organization_id", sa.Uuid, nullable=False),
        sa.Column("name", sa.String(100), nullable=False),
        sa.Column("type", sa.String(30), nullable=False),
        sa.Column("base_url", sa.String(500)),
        sa.Column("default_model", sa.String(200)),
        sa.Column("encrypted_api_key", sa.LargeBinary),
        sa.Column("encryption_key_id", sa.String(100)),
        sa.Column("is_default", sa.Boolean, server_default=sa.text("false"), nullable=False),
        sa.Column("enabled", sa.Boolean, server_default=sa.text("true"), nullable=False),
        sa.Column("created_by_id", sa.Uuid, nullable=False),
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
        sa.PrimaryKeyConstraint("id", name="pk_llm_provider_configs"),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organizations.id"],
            name="fk_llm_provider_configs_organization_id_organizations",
        ),
        sa.ForeignKeyConstraint(
            ["created_by_id"], ["users.id"], name="fk_llm_provider_configs_created_by_id_users"
        ),
        sa.ForeignKeyConstraint(
            ["updated_by_id"], ["users.id"], name="fk_llm_provider_configs_updated_by_id_users"
        ),
        sa.UniqueConstraint(
            "organization_id", "name", name="uq_llm_provider_configs_organization_id_name"
        ),
        sa.UniqueConstraint(
            "id", "organization_id", name="uq_llm_provider_configs_id_organization_id"
        ),
        sa.CheckConstraint(f"type IN {TYPES}", name="ck_llm_provider_configs_type_valid"),
        sa.CheckConstraint(
            "(encrypted_api_key IS NULL) = (encryption_key_id IS NULL)",
            name="ck_llm_provider_configs_key_has_key_id",
        ),
    )
    op.create_index(
        "uq_llm_provider_configs_one_default",
        "llm_provider_configs",
        ["organization_id"],
        unique=True,
        postgresql_where=sa.text("is_default"),
    )
    op.execute(
        "CREATE TRIGGER trg_llm_provider_configs_set_updated_at BEFORE UPDATE ON "
        "llm_provider_configs FOR EACH ROW EXECUTE FUNCTION set_updated_at()"
    )


def downgrade() -> None:
    op.drop_table("llm_provider_configs")
