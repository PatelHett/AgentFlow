"""A workflow name is unique within its project only while the workflow is live.

Deleting a workflow archives it (``archived_at``) so its Executions, approvals and audit stay. The
old ``(project_id, name)`` constraint kept the name taken forever; a partial unique index frees it.
Restoring an archived workflow whose name is now in use is refused (409).

Revision ID: 0018
Revises: 0017
"""

import sqlalchemy as sa
from alembic import op

revision = "0018"
down_revision = "0017"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.drop_constraint("uq_workflows_project_id_name", "workflows", type_="unique")
    op.create_index(
        "uq_workflows_project_id_name_live",
        "workflows",
        ["project_id", "name"],
        unique=True,
        postgresql_where=sa.text("archived_at IS NULL"),
    )


def downgrade() -> None:
    # Fails if a live and an archived workflow share a name: rename one first.
    op.drop_index("uq_workflows_project_id_name_live", table_name="workflows")
    op.create_unique_constraint("uq_workflows_project_id_name", "workflows", ["project_id", "name"])
