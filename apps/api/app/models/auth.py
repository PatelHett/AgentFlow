import datetime as dt
import uuid

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    LargeBinary,
    String,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, CreatedAtMixin, IdMixin, TimestampMixin
from app.models.enums import Role, sql_in

INVITABLE_ROLES = (Role.ADMIN, Role.EDITOR, Role.VIEWER)


class AuthSession(IdMixin, TimestampMixin, Base):
    """A revocable server-side login session. Belongs to a user, not to an organization.

    Only the SHA-256 hash of the refresh token is stored; the token itself is never persisted.
    """

    __tablename__ = "auth_sessions"

    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"), index=True)
    refresh_token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    expires_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True))


class AuthRotatedRefreshToken(CreatedAtMixin, Base):
    """Hash of a refresh token that has been rotated away. Presenting one again means the token
    was copied (reuse), so the whole session is revoked. Only the SHA-256 hash is stored."""

    __tablename__ = "auth_rotated_refresh_tokens"

    token_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    session_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("auth_sessions.id", ondelete="CASCADE"), index=True
    )


class OrganizationInvitation(IdMixin, TimestampMixin, Base):
    """Single-use, expiring invitation to join an organization. Only the token hash is stored."""

    __tablename__ = "organization_invitations"

    organization_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("organizations.id"), index=True)
    email: Mapped[str] = mapped_column(String(320))
    role: Mapped[str] = mapped_column(String(20))
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    invited_by_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    expires_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True))
    accepted_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True))
    accepted_by_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    revoked_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (
        CheckConstraint(
            f"role IN {sql_in(tuple(r.value for r in INVITABLE_ROLES))}", name="role_valid"
        ),
        CheckConstraint(
            "(accepted_at IS NULL) = (accepted_by_id IS NULL)", name="accepted_consistent"
        ),
        Index(
            "uq_organization_invitations_open_email",
            "organization_id",
            text("lower(email)"),
            unique=True,
            postgresql_where=text("accepted_at IS NULL AND revoked_at IS NULL"),
        ),
    )


class OAuthState(IdMixin, TimestampMixin, Base):
    """A pending OAuth authorization (ADR-013): single use, expiring, bound to user + organization.

    Only the SHA-256 hash of `state` is stored. The PKCE verifier is stored encrypted.
    """

    __tablename__ = "oauth_states"

    organization_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("organizations.id"), index=True)
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    provider: Mapped[str] = mapped_column(String(50))
    state_hash: Mapped[str] = mapped_column(String(64), unique=True)
    encrypted_code_verifier: Mapped[bytes] = mapped_column(LargeBinary)
    encryption_key_id: Mapped[str] = mapped_column(String(100))
    # SHA-256 of the nonce in the cookie set by the browser that started the flow (None: legacy).
    browser_binding_hash: Mapped[str | None] = mapped_column(String(64))
    expires_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True))
    consumed_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True))
