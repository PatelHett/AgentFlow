import uuid

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import Organization, OrganizationMember, User
from app.models.enums import Role
from app.repositories.errors import NotAMemberError
from app.repositories.scoped import OrgScope


class IdentityRepository:
    """Users, organizations and memberships. These are not themselves organization-scoped."""

    def __init__(self, session: Session) -> None:
        self.session = session

    def create_user(self, *, email: str, display_name: str) -> User:
        user = User(email=email, display_name=display_name)
        self.session.add(user)
        self.session.flush()
        return user

    def get_user_by_email(self, email: str) -> User | None:
        query = select(User).where(func.lower(User.email) == email.lower())
        return self.session.scalars(query).one_or_none()

    def create_organization(self, *, name: str, slug: str, owner_id: uuid.UUID) -> Organization:
        org = Organization(name=name, slug=slug)
        self.session.add(org)
        self.session.flush()
        self.add_member(org.id, owner_id, Role.OWNER)
        return org

    def add_member(
        self, organization_id: uuid.UUID, user_id: uuid.UUID, role: Role
    ) -> OrganizationMember:
        member = OrganizationMember(
            organization_id=organization_id, user_id=user_id, role=role.value
        )
        self.session.add(member)
        self.session.flush()
        return member

    def open_scope(self, user_id: uuid.UUID, organization_id: uuid.UUID) -> OrgScope:
        """Grant access to an organization only if the user is a member of it."""
        query = select(OrganizationMember).where(
            OrganizationMember.organization_id == organization_id,
            OrganizationMember.user_id == user_id,
        )
        member = self.session.scalars(query).one_or_none()
        if member is None:
            raise NotAMemberError("user is not a member of this organization")
        return OrgScope(organization_id=organization_id, user_id=user_id, role=Role(member.role))

    def get_user(self, user_id: uuid.UUID) -> User | None:
        return self.session.get(User, user_id)

    def list_memberships(self, user_id: uuid.UUID) -> list[tuple[Organization, Role]]:
        """The organizations a user belongs to, with the user's role in each."""
        query = (
            select(Organization, OrganizationMember.role)
            .join(OrganizationMember, OrganizationMember.organization_id == Organization.id)
            .where(OrganizationMember.user_id == user_id)
            .order_by(Organization.name, Organization.id)
        )
        return [(org, Role(role)) for org, role in self.session.execute(query).all()]
