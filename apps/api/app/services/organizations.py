import uuid

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models.enums import Role
from app.repositories.errors import NotAMemberError
from app.repositories.identity import IdentityRepository
from app.repositories.org_members import MemberRepository
from app.repositories.scoped import AuditLogRepository, OrgScope
from app.schemas.organizations import MemberResponse, OrganizationCreate, OrganizationResponse
from app.services.auth import Principal
from app.services.authorization import Permission, require
from app.services.errors import (
    ConflictError,
    LastOwnerError,
    NotFoundError,
    PermissionDeniedError,
)


class OrganizationService:
    """Organizations of the authenticated principal."""

    def __init__(self, session: Session) -> None:
        self._db = session
        self._identity = IdentityRepository(session)

    def create(self, principal: Principal, body: OrganizationCreate) -> OrganizationResponse:
        try:
            org = self._identity.create_organization(
                name=body.name, slug=body.slug, owner_id=principal.user_id
            )
            self._db.commit()
        except IntegrityError as exc:
            self._db.rollback()
            raise ConflictError("slug already taken") from exc
        return OrganizationResponse(id=org.id, name=org.name, slug=org.slug)

    def list_for(self, principal: Principal) -> list[OrganizationResponse]:
        return [
            OrganizationResponse(id=org.id, name=org.name, slug=org.slug)
            for org, _role in self._identity.list_memberships(principal.user_id)
        ]

    def open_scope(self, principal: Principal, organization_id: uuid.UUID) -> OrgScope:
        """The only way a request gets an OrgScope: authenticated user + a membership row.

        The organization id comes from the URL, so it is only ever a *selector*: access follows
        from the membership check, and a non-member learns nothing (404, same as nonexistent).
        """
        try:
            return self._identity.open_scope(principal.user_id, organization_id)
        except NotAMemberError as exc:
            raise NotFoundError("organization") from exc


class MembershipService:
    """Members of one organization."""

    def __init__(self, session: Session, scope: OrgScope) -> None:
        self._db = session
        self._scope = scope
        self._members = MemberRepository(session, scope)
        self._audit = AuditLogRepository(session, scope)

    def list_members(self) -> list[MemberResponse]:
        require(self._scope, Permission.ORG_READ)
        return [
            MemberResponse(
                user_id=user.id,
                email=user.email,
                display_name=user.display_name,
                role=m.role,
                joined_at=m.created_at,
            )
            for m, user in self._members.list_with_users()
        ]

    def change_role(self, user_id: uuid.UUID, new_role: Role) -> None:
        require(self._scope, Permission.MEMBERS_MANAGE)
        target = self._members.get_by_user(user_id)
        if target is None:
            raise NotFoundError("member")
        self._guard_owner_changes(target.role, new_role)
        self._members.update(target.id, role=new_role.value)
        self._audit.record(
            "member.role_changed",
            "user",
            resource_id=user_id,
            details={"from": target.role, "to": new_role.value},
        )
        self._db.commit()

    def remove(self, user_id: uuid.UUID) -> None:
        require(self._scope, Permission.MEMBERS_MANAGE)
        target = self._members.get_by_user(user_id)
        if target is None:
            raise NotFoundError("member")
        self._guard_owner_changes(target.role, None)
        self._members.delete(target.id)
        self._audit.record("member.removed", "user", resource_id=user_id)
        self._db.commit()

    def _guard_owner_changes(self, current: str, new: Role | None) -> None:
        """Only an Owner may grant, revoke or remove ownership; the last Owner must stay.

        Admins manage Editors and Viewers only: touching an Admin's role, removing an Admin or
        granting Admin also needs an Owner.
        """
        touches_admin = current == Role.ADMIN.value or new is Role.ADMIN
        if touches_admin and self._scope.role is not Role.OWNER:
            raise PermissionDeniedError("only an owner may manage admins")
        touches_owner = current == Role.OWNER.value or new is Role.OWNER
        if touches_owner and self._scope.role is not Role.OWNER:
            raise PermissionDeniedError("only an owner may change ownership")
        losing_owner = current == Role.OWNER.value and new is not Role.OWNER
        if losing_owner and self._members.count_owners() <= 1:
            raise LastOwnerError
