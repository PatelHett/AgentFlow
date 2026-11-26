"""Memory entries (ADR-026) as one caller may see them: always inside one organization, and a
member sees organization-wide entries and their own user-scoped ones; Admin and Owner see all."""

import datetime as dt
import uuid
from collections.abc import Sequence
from typing import Any, cast

from sqlalchemy import ColumnElement, CursorResult, and_, delete, func, or_, select
from sqlalchemy.orm import Session

from app.models import MemoryEntry, OrganizationMemorySetting
from app.repositories.scoped import OrgScope

DEFAULT_RETENTION_DAYS = 90


class MemoryRepository:
    def __init__(self, session: Session, scope: OrgScope, *, sees_all: bool) -> None:
        self.session = session
        self.scope = scope
        self.sees_all = sees_all

    def _visible(self) -> list[ColumnElement[bool]]:
        e = MemoryEntry
        live = or_(e.expires_at.is_(None), e.expires_at > func.clock_timestamp())
        conditions = [e.organization_id == self.scope.organization_id, live]
        if not self.sees_all:
            conditions.append(
                and_(
                    e.scope == "persistent",
                    or_(e.user_id.is_(None), e.user_id == self.scope.user_id),
                )
            )
        return conditions

    def list(
        self,
        *,
        scope: str | None,
        namespace: str | None,
        user_id: uuid.UUID | None,
        after: tuple[dt.datetime, uuid.UUID] | None,
        limit: int,
    ) -> Sequence[MemoryEntry]:
        e = MemoryEntry
        query = select(e).where(*self._visible())
        if scope is not None:
            query = query.where(e.scope == scope)
        if namespace is not None:
            query = query.where(e.namespace == namespace)
        if user_id is not None:
            query = query.where(e.user_id == user_id)
        if after is not None:
            query = query.where(
                or_(e.updated_at < after[0], and_(e.updated_at == after[0], e.id < after[1]))
            )
        query = query.order_by(e.updated_at.desc(), e.id.desc()).limit(limit)
        return self.session.scalars(query).all()

    def get(self, entry_id: uuid.UUID) -> MemoryEntry | None:
        return self.session.scalars(
            select(MemoryEntry).where(MemoryEntry.id == entry_id, *self._visible())
        ).one_or_none()

    def may_delete(self, entry: MemoryEntry) -> bool:
        """Admin and Owner delete anything; others only their own user-scoped entries."""
        return self.sees_all or entry.user_id == self.scope.user_id

    def delete(self, entry: MemoryEntry) -> None:
        self.session.execute(
            delete(MemoryEntry).where(
                MemoryEntry.id == entry.id,
                MemoryEntry.organization_id == self.scope.organization_id,
            )
        )
        self.session.expire_all()

    def delete_namespace(self, namespace: str) -> int:
        """Delete every entry of ``namespace`` the caller may delete; returns the count."""
        e = MemoryEntry
        conditions = [e.organization_id == self.scope.organization_id, e.namespace == namespace]
        if not self.sees_all:
            conditions.append(e.user_id == self.scope.user_id)
        result = cast(CursorResult[Any], self.session.execute(delete(e).where(*conditions)))
        removed = result.rowcount
        self.session.expire_all()
        return int(removed)

    # -- the organization setting ---------------------------------------------------------

    def settings(self) -> OrganizationMemorySetting | None:
        return self.session.get(OrganizationMemorySetting, self.scope.organization_id)

    def save_settings(
        self, memory_enabled: bool | None, retention_days: int | None
    ) -> OrganizationMemorySetting:
        row = self.settings()
        if row is None:
            row = OrganizationMemorySetting(
                organization_id=self.scope.organization_id,
                memory_enabled=False,
                retention_days=DEFAULT_RETENTION_DAYS,
            )
            self.session.add(row)
        if memory_enabled is not None:
            row.memory_enabled = memory_enabled
        if retention_days is not None:
            row.retention_days = retention_days
        row.updated_by_id = self.scope.user_id
        self.session.flush()
        return row
