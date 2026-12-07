"""Indexes for execution history filters and the usage dashboard.

The history list and every dashboard view read one organization's executions by creation time
(newest first, or a time window); the trigger filter narrows the same order. Search (workflow
name, failure reason) runs on the rows these indexes already narrow to the organization.

Revision ID: 0020
Revises: 0019
"""

import sqlalchemy as sa
from alembic import op

revision = "0020"
down_revision = "0019"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_index(
        "ix_workflow_executions_org_created",
        "workflow_executions",
        ["organization_id", sa.text("created_at DESC"), sa.text("id DESC")],
    )
    op.create_index(
        "ix_workflow_executions_org_trigger_created",
        "workflow_executions",
        ["organization_id", "trigger_type", sa.text("created_at DESC")],
    )
    op.create_index(
        "ix_approval_requests_org_created",
        "approval_requests",
        ["organization_id", "created_at"],
    )


def downgrade() -> None:
    op.drop_index("ix_approval_requests_org_created", table_name="approval_requests")
    op.drop_index("ix_workflow_executions_org_trigger_created", table_name="workflow_executions")
    op.drop_index("ix_workflow_executions_org_created", table_name="workflow_executions")
