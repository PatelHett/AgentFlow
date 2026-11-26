"""Workflow import records and organization Templates (ADR-030, ADR-029).

* ``workflow_imports``: one row per accepted import. It holds the Bundle graph (with ``agent_key``
  placeholders) and the new Agents until a person has published them and finishes the import;
  only then is Workflow Version 1 written (Workflows have no draft state).
* ``agent_definitions.imported_unreviewed``: the flag "imported, review before running";
  ``source``: ``built-in``, ``template:<id>`` or ``import``.
* ``workflows.origin``: where a clone came from (Template slug and version, or Template id);
  metadata, never part of the immutable definition.
* ``workflow_templates``: organization Templates, immutable apart from ``published_at``.

Revision ID: 0016
Revises: 0013
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0016"
down_revision = "0013"
branch_labels = None
depends_on = None

_VERSION_COLS = [
    "workflow_versions.id",
    "workflow_versions.workflow_id",
    "workflow_versions.organization_id",
]


def upgrade() -> None:
    op.add_column("agent_definitions", sa.Column("source", sa.String(100), nullable=True))
    op.add_column(
        "agent_definitions",
        sa.Column(
            "imported_unreviewed", sa.Boolean, nullable=False, server_default=sa.text("false")
        ),
    )
    op.add_column("workflows", sa.Column("origin", postgresql.JSONB, nullable=True))

    op.create_table(
        "workflow_imports",
        sa.Column("id", sa.Uuid, server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("organization_id", sa.Uuid, nullable=False),
        sa.Column("workflow_id", sa.Uuid, nullable=False),
        sa.Column("imported_by_id", sa.Uuid, nullable=False),
        sa.Column("bundle_hash", sa.String(64), nullable=False),
        sa.Column("bundle_schema_version", sa.String(10), nullable=False),
        sa.Column("definition", postgresql.JSONB, nullable=False),
        sa.Column("agent_ids", postgresql.JSONB, nullable=False),
        sa.Column("workflow_version_id", sa.Uuid, nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("clock_timestamp()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id", name="pk_workflow_imports"),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organizations.id"],
            name="fk_workflow_imports_organization_id_organizations",
        ),
        sa.ForeignKeyConstraint(
            ["workflow_id", "organization_id"],
            ["workflows.id", "workflows.organization_id"],
            name="fk_workflow_imports_workflow_id_organization_id_workflows",
        ),
        sa.ForeignKeyConstraint(
            ["imported_by_id"], ["users.id"], name="fk_workflow_imports_imported_by_id_users"
        ),
        sa.ForeignKeyConstraint(
            ["workflow_version_id", "workflow_id", "organization_id"],
            _VERSION_COLS,
            name="fk_workflow_imports_version_org",
        ),
        sa.UniqueConstraint("workflow_id", name="uq_workflow_imports_workflow_id"),
        sa.UniqueConstraint("id", "organization_id", name="uq_workflow_imports_id_organization_id"),
        sa.CheckConstraint(
            "(finished_at IS NULL) = (workflow_version_id IS NULL)",
            name="ck_workflow_imports_finished_has_version",
        ),
    )
    op.create_index(
        "ix_workflow_imports_organization_id_created_at",
        "workflow_imports",
        ["organization_id", "created_at"],
    )

    op.create_table(
        "workflow_templates",
        sa.Column("id", sa.Uuid, server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("organization_id", sa.Uuid, nullable=False),
        sa.Column("name", sa.String(200), nullable=False),
        sa.Column("description", sa.Text, nullable=False, server_default=""),
        sa.Column("bundle", postgresql.JSONB, nullable=False),
        sa.Column("source_workflow_id", sa.Uuid, nullable=False),
        sa.Column("source_workflow_version_id", sa.Uuid, nullable=False),
        sa.Column("created_by_id", sa.Uuid, nullable=False),
        sa.Column("published_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("clock_timestamp()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id", name="pk_workflow_templates"),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organizations.id"],
            name="fk_workflow_templates_organization_id_organizations",
        ),
        sa.ForeignKeyConstraint(
            ["source_workflow_version_id", "source_workflow_id", "organization_id"],
            _VERSION_COLS,
            name="fk_workflow_templates_source_version_org",
        ),
        sa.ForeignKeyConstraint(
            ["created_by_id"], ["users.id"], name="fk_workflow_templates_created_by_id_users"
        ),
        sa.UniqueConstraint(
            "organization_id", "name", name="uq_workflow_templates_organization_id_name"
        ),
        sa.UniqueConstraint(
            "id", "organization_id", name="uq_workflow_templates_id_organization_id"
        ),
    )
    # immutable apart from the publish state (ADR-029)
    op.execute(
        """
        CREATE FUNCTION workflow_templates_guard_update() RETURNS trigger AS $$
        BEGIN
            IF NEW.id IS DISTINCT FROM OLD.id
               OR NEW.organization_id IS DISTINCT FROM OLD.organization_id
               OR NEW.name IS DISTINCT FROM OLD.name
               OR NEW.description IS DISTINCT FROM OLD.description
               OR NEW.bundle IS DISTINCT FROM OLD.bundle
               OR NEW.source_workflow_id IS DISTINCT FROM OLD.source_workflow_id
               OR NEW.source_workflow_version_id IS DISTINCT FROM OLD.source_workflow_version_id
               OR NEW.created_by_id IS DISTINCT FROM OLD.created_by_id
               OR NEW.created_at IS DISTINCT FROM OLD.created_at THEN
                RAISE EXCEPTION 'workflow_templates are immutable apart from published_at';
            END IF;
            RETURN NEW;
        END;
        $$ LANGUAGE plpgsql
        """
    )
    op.execute(
        "CREATE TRIGGER trg_workflow_templates_guard BEFORE UPDATE ON workflow_templates "
        "FOR EACH ROW EXECUTE FUNCTION workflow_templates_guard_update()"
    )


def downgrade() -> None:
    op.drop_table("workflow_templates")
    op.execute("DROP FUNCTION workflow_templates_guard_update()")
    op.drop_table("workflow_imports")
    op.drop_column("workflows", "origin")
    op.drop_column("agent_definitions", "imported_unreviewed")
    op.drop_column("agent_definitions", "source")
