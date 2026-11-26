"""Remember rotated refresh tokens (ADR-004) and bind OAuth state to a browser (ADR-013).

Revision ID: 0009_rotated_refresh_tokens
Revises: 0008
"""

import sqlalchemy as sa
from alembic import op

revision = "0009_rotated_refresh_tokens"
down_revision = "0008"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "auth_rotated_refresh_tokens",
        sa.Column("token_hash", sa.String(64), nullable=False),
        sa.Column("session_id", sa.Uuid, nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("clock_timestamp()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("token_hash", name="pk_auth_rotated_refresh_tokens"),
        sa.ForeignKeyConstraint(
            ["session_id"],
            ["auth_sessions.id"],
            name="fk_auth_rotated_refresh_tokens_session_id_auth_sessions",
            ondelete="CASCADE",
        ),
    )
    op.create_index(
        "ix_auth_rotated_refresh_tokens_session_id", "auth_rotated_refresh_tokens", ["session_id"]
    )

    # Hash of the nonce held in an HttpOnly cookie by the browser that started the OAuth flow.
    op.add_column("oauth_states", sa.Column("browser_binding_hash", sa.String(64)))


def downgrade() -> None:
    op.drop_column("oauth_states", "browser_binding_hash")
    op.drop_table("auth_rotated_refresh_tokens")
