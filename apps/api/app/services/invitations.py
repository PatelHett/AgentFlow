import datetime as dt
import uuid

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.models.enums import Role
from app.repositories.auth import InvitationTokenRepository, OrganizationInvitationRepository
from app.repositories.identity import IdentityRepository
from app.repositories.org_members import MemberRepository
from app.repositories.scoped import AuditLogRepository, OrgScope
from app.schemas.organizations import (
    InvitationAccepted,
    InvitationCreate,
    InvitationCreated,
    InvitationResponse,
)
from app.services.auth import Clock, Principal
from app.services.authorization import Permission, require
from app.services.errors import (
    ConflictError,
    InvalidInvitationError,
    NotFoundError,
    PermissionDeniedError,
)
from app.services.tokens import hash_token, new_opaque_token


class InvitationService:
    """Invitations issued by one organization."""

    def __init__(self, session: Session, scope: OrgScope, settings: Settings, clock: Clock) -> None:
        self._db = session
        self._scope = scope
        self._settings = settings
        self._clock = clock
        self._invitations = OrganizationInvitationRepository(session, scope)
        self._members = MemberRepository(session, scope)
        self._audit = AuditLogRepository(session, scope)

    def create(self, body: InvitationCreate) -> InvitationCreated:
        require(self._scope, Permission.INVITATIONS_MANAGE)
        if body.role == Role.ADMIN.value and self._scope.role is not Role.OWNER:
            raise PermissionDeniedError("only an owner may grant admin")
        email = body.email.strip().lower()
        now = self._clock()
        if any(user.email.lower() == email for _m, user in self._members.list_with_users()):
            raise ConflictError("already a member")
        # A new invitation supersedes any still-open one for the same address.
        self._invitations.revoke_open_for_email(email, now)
        token = new_opaque_token()
        row = self._invitations.add(
            email=email,
            role=body.role,
            token_hash=hash_token(token),
            invited_by_id=self._scope.user_id,
            expires_at=now + dt.timedelta(seconds=self._settings.invitation_ttl_seconds),
        )
        self._audit.record(
            "invitation.created", "invitation", resource_id=row.id, details={"role": body.role}
        )
        self._db.commit()
        return InvitationCreated(
            id=row.id, email=row.email, role=row.role, expires_at=row.expires_at, token=token
        )

    def list_open(self) -> list[InvitationResponse]:
        require(self._scope, Permission.INVITATIONS_MANAGE)
        return [
            InvitationResponse(id=i.id, email=i.email, role=i.role, expires_at=i.expires_at)
            for i in self._invitations.list_open(self._clock())
        ]

    def revoke(self, invitation_id: uuid.UUID) -> None:
        require(self._scope, Permission.INVITATIONS_MANAGE)
        row = self._invitations.get(invitation_id)
        if row is None or row.accepted_at is not None:
            raise NotFoundError("invitation")
        self._invitations.update(row.id, revoked_at=self._clock())
        self._audit.record("invitation.revoked", "invitation", resource_id=row.id)
        self._db.commit()


class InvitationAcceptanceService:
    """Redeems an invitation token for the authenticated user."""

    def __init__(self, session: Session, clock: Clock) -> None:
        self._db = session
        self._clock = clock
        self._tokens = InvitationTokenRepository(session)
        self._identity = IdentityRepository(session)

    def accept(self, principal: Principal, token: str) -> InvitationAccepted:
        invitation = self._tokens.get_by_token_hash(hash_token(token))
        user = self._identity.get_user(principal.user_id)
        # One generic error for every failure, so a caller learns nothing about why.
        if invitation is None or user is None or user.email.lower() != invitation.email.lower():
            raise InvalidInvitationError("invitation not usable")
        now = self._clock()
        if not self._tokens.consume(invitation.id, user_id=user.id, now=now):
            raise InvalidInvitationError("invitation not usable")
        try:
            self._identity.add_member(invitation.organization_id, user.id, Role(invitation.role))
        except IntegrityError as exc:  # already a member: undo the consumption too
            self._db.rollback()
            raise InvalidInvitationError("invitation not usable") from exc
        scope = self._identity.open_scope(user.id, invitation.organization_id)
        AuditLogRepository(self._db, scope).record(
            "invitation.accepted", "invitation", resource_id=invitation.id
        )
        self._db.commit()
        return InvitationAccepted(organization_id=invitation.organization_id, role=invitation.role)
