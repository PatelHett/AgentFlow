"""Human approvals (ADR-014): tool binding, single use, requester and immutable history.

Extends the ADR-003 ``approval_requests`` table: the columns that bind an approval to one Tool
call (``tool_name`` + ``arguments_digest``), who asked (``requested_by_id``) and when the grant
was used (``consumed_at``). A trigger makes decided rows immutable (the only permitted write is
marking an approved grant as used, once) and keeps the question of a pending request fixed.

Revision ID: 0008
Revises: 0007
"""

import sqlalchemy as sa
from alembic import op

revision = "0008"
down_revision = "0007"
branch_labels = None
depends_on = None

# columns a decision may set on a pending request (everything else is fixed once asked)
DECISION_COLUMNS = "ARRAY['status','decided_by_id','decided_at','decision_comment','updated_at']"


def upgrade() -> None:
    op.add_column("approval_requests", sa.Column("requested_by_id", sa.Uuid, nullable=True))
    op.add_column("approval_requests", sa.Column("tool_name", sa.String(100), nullable=True))
    op.add_column("approval_requests", sa.Column("arguments_digest", sa.String(64), nullable=True))
    op.add_column(
        "approval_requests", sa.Column("consumed_at", sa.DateTime(timezone=True), nullable=True)
    )
    op.create_foreign_key(
        "fk_approval_requests_requested_by_id_users",
        "approval_requests",
        "users",
        ["requested_by_id"],
        ["id"],
    )
    op.create_check_constraint(
        "ck_approval_requests_tool_binding",
        "approval_requests",
        "(tool_name IS NULL) = (arguments_digest IS NULL)",
    )
    op.create_check_constraint(
        "ck_approval_requests_consumed_only_when_approved",
        "approval_requests",
        "consumed_at IS NULL OR status = 'approved'",
    )
    op.create_index(
        "ix_approval_requests_org_status_created",
        "approval_requests",
        ["organization_id", "status", sa.text("created_at DESC")],
    )
    op.execute(
        f"""
        CREATE FUNCTION approval_requests_guard() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            IF TG_OP = 'DELETE' THEN
                IF OLD.status <> 'pending' THEN
                    RAISE EXCEPTION 'approval_requests is immutable: a decided request cannot be '
                        'deleted' USING ERRCODE = 'restrict_violation';
                END IF;
                RETURN OLD;
            END IF;
            IF OLD.status = 'pending' THEN
                IF (to_jsonb(NEW) - {DECISION_COLUMNS}) IS DISTINCT FROM
                   (to_jsonb(OLD) - {DECISION_COLUMNS}) THEN
                    RAISE EXCEPTION 'approval_requests is immutable: a request cannot be '
                        'rewritten after it was asked' USING ERRCODE = 'restrict_violation';
                END IF;
                RETURN NEW;
            END IF;
            -- decided: only "this approved grant was used", once
            IF OLD.consumed_at IS NOT NULL
               OR (to_jsonb(NEW) - ARRAY['consumed_at','updated_at'])
                  IS DISTINCT FROM (to_jsonb(OLD) - ARRAY['consumed_at','updated_at']) THEN
                RAISE EXCEPTION 'approval_requests is immutable: a decided request cannot be '
                    'changed' USING ERRCODE = 'restrict_violation';
            END IF;
            RETURN NEW;
        END $$
        """
    )
    op.execute(
        "CREATE TRIGGER trg_approval_requests_guard BEFORE UPDATE OR DELETE "
        "ON approval_requests FOR EACH ROW EXECUTE FUNCTION approval_requests_guard()"
    )


def downgrade() -> None:
    op.execute("DROP TRIGGER trg_approval_requests_guard ON approval_requests")
    op.execute("DROP FUNCTION approval_requests_guard()")
    op.drop_index("ix_approval_requests_org_status_created", table_name="approval_requests")
    op.drop_constraint(
        "ck_approval_requests_consumed_only_when_approved", "approval_requests", type_="check"
    )
    op.drop_constraint("ck_approval_requests_tool_binding", "approval_requests", type_="check")
    op.drop_constraint(
        "fk_approval_requests_requested_by_id_users", "approval_requests", type_="foreignkey"
    )
    op.drop_column("approval_requests", "consumed_at")
    op.drop_column("approval_requests", "arguments_digest")
    op.drop_column("approval_requests", "tool_name")
    op.drop_column("approval_requests", "requested_by_id")
