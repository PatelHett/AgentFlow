import uuid

from sqlalchemy import func, select

from app.models import OrganizationMember, User
from app.models.enums import Role
from app.repositories.scoped import ScopedRepository


class MemberRepository(ScopedRepository[OrganizationMember]):
    """Memberships of the scope's organization."""

    model = OrganizationMember

    def get_by_user(self, user_id: uuid.UUID) -> OrganizationMember | None:
        return self.session.scalars(
            self._scoped().where(OrganizationMember.user_id == user_id)
        ).one_or_none()

    def count_owners(self) -> int:
        count = self.session.scalar(
            select(func.count())
            .select_from(OrganizationMember)
            .where(
                OrganizationMember.organization_id == self.scope.organization_id,
                OrganizationMember.role == Role.OWNER.value,
            )
        )
        return count or 0

    def count_approvers_other_than(self, user_id: uuid.UUID) -> int:
        """Admins and owners who could decide an approval besides ``user_id``."""
        count = self.session.scalar(
            select(func.count())
            .select_from(OrganizationMember)
            .where(
                OrganizationMember.organization_id == self.scope.organization_id,
                OrganizationMember.role.in_((Role.OWNER.value, Role.ADMIN.value)),
                OrganizationMember.user_id != user_id,
            )
        )
        return count or 0

    def list_with_users(self) -> list[tuple[OrganizationMember, User]]:
        query = (
            select(OrganizationMember, User)
            .join(User, User.id == OrganizationMember.user_id)
            .where(OrganizationMember.organization_id == self.scope.organization_id)
            .order_by(OrganizationMember.created_at, OrganizationMember.id)
        )
        return [(m, u) for m, u in self.session.execute(query).all()]
