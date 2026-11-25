import datetime as dt
import uuid
from collections.abc import Sequence

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from app.models import AuthSession, OrganizationInvitation
from app.repositories.scoped import ScopedRepository


class SessionRepository:
    """Server-side login sessions (user-level, so not organization-scoped)."""

    def __init__(self, session: Session) -> None:
        self.session = session

    def create(
        self, *, user_id: uuid.UUID, refresh_token_hash: str, expires_at: dt.datetime
    ) -> AuthSession:
        row = AuthSession(
            user_id=user_id, refresh_token_hash=refresh_token_hash, expires_at=expires_at
        )
        self.session.add(row)
        self.session.flush()
        return row

    def get(self, session_id: uuid.UUID) -> AuthSession | None:
        return self.session.get(AuthSession, session_id)

    def get_by_refresh_hash(self, refresh_token_hash: str) -> AuthSession | None:
        # Row lock so two concurrent refreshes with the same token cannot both succeed.
        query = (
            select(AuthSession)
            .where(AuthSession.refresh_token_hash == refresh_token_hash)
            .with_for_update()
        )
        return self.session.scalars(query).one_or_none()

    def rotate(self, row: AuthSession, new_refresh_token_hash: str) -> None:
        row.refresh_token_hash = new_refresh_token_hash
        self.session.flush()

    def revoke(self, row: AuthSession, now: dt.datetime) -> None:
        if row.revoked_at is None:
            row.revoked_at = now
            self.session.flush()


class OrganizationInvitationRepository(ScopedRepository[OrganizationInvitation]):
    """Invitations issued by one organization."""

    model = OrganizationInvitation

    def list_open(self, now: dt.datetime) -> Sequence[OrganizationInvitation]:
        query = (
            self._scoped()
            .where(
                OrganizationInvitation.accepted_at.is_(None),
                OrganizationInvitation.revoked_at.is_(None),
                OrganizationInvitation.expires_at > now,
            )
            .order_by(OrganizationInvitation.created_at)
        )
        return self.session.scalars(query).all()

    def revoke_open_for_email(self, email: str, now: dt.datetime) -> None:
        self.session.execute(
            update(OrganizationInvitation)
            .where(
                OrganizationInvitation.organization_id == self.scope.organization_id,
                func.lower(OrganizationInvitation.email) == email.lower(),
                OrganizationInvitation.accepted_at.is_(None),
                OrganizationInvitation.revoked_at.is_(None),
            )
            .values(revoked_at=now)
        )
        self.session.flush()


class InvitationTokenRepository:
    """Finds invitations by token hash and consumes them atomically.

    This is deliberately not organization-scoped: the holder of the secret token proves the right
    to see that one invitation, and nothing else.
    """

    def __init__(self, session: Session) -> None:
        self.session = session

    def get_by_token_hash(self, token_hash: str) -> OrganizationInvitation | None:
        query = select(OrganizationInvitation).where(
            OrganizationInvitation.token_hash == token_hash
        )
        return self.session.scalars(query).one_or_none()

    def consume(self, invitation_id: uuid.UUID, *, user_id: uuid.UUID, now: dt.datetime) -> bool:
        """Mark the invitation accepted if it is still open; False if it cannot be used."""
        accepted = self.session.scalars(
            update(OrganizationInvitation)
            .where(
                OrganizationInvitation.id == invitation_id,
                OrganizationInvitation.accepted_at.is_(None),
                OrganizationInvitation.revoked_at.is_(None),
                OrganizationInvitation.expires_at > now,
            )
            .values(accepted_at=now, accepted_by_id=user_id)
            .returning(OrganizationInvitation.id)
        ).all()
        return len(accepted) == 1
