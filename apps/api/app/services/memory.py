"""The user-facing side of memory (ADR-026): view and delete entries, the organization switch.

Agents write through the Tools only; there is no edit here. A deletion is a hard delete, audited
without the value. An entry the caller may not see is a 404 (never a 403), so existence does not
leak across tenants or between members.
"""

import uuid

from sqlalchemy.orm import Session

from agentflow_tools.redaction import redact_text
from app.models import MemoryEntry
from app.models.enums import Role
from app.repositories.memory import DEFAULT_RETENTION_DAYS, MemoryRepository
from app.repositories.scoped import AuditLogRepository, OrgScope
from app.schemas.memory import (
    MemoryDeleted,
    MemoryEntryDetail,
    MemoryEntryResponse,
    MemoryList,
    MemorySettingsResponse,
    MemorySettingsUpdate,
)
from app.services.authorization import ROLE_PERMISSIONS, Permission, require
from app.services.errors import NotFoundError, PermissionDeniedError
from app.services.pagination import decode_time_cursor, encode_time_cursor

DEFAULT_PAGE = 50
MAX_PAGE = 200


def _metadata(entry: MemoryEntry) -> dict[str, object]:
    return {
        "id": entry.id,
        "scope": entry.scope,
        "namespace": entry.namespace,
        "key": entry.key,
        "size": len(entry.value.encode()),
        "user_id": entry.user_id,
        "execution_id": entry.execution_id,
        "provenance": entry.provenance,
        "expires_at": entry.expires_at,
        "created_at": entry.created_at,
        "updated_at": entry.updated_at,
    }


class MemoryService:
    def __init__(self, session: Session, scope: OrgScope) -> None:
        self._scope = scope
        self._session = session
        sees_all = Permission.MEMORY_MANAGE in ROLE_PERMISSIONS.get(scope.role, frozenset())
        self._repo = MemoryRepository(session, scope, sees_all=sees_all)
        self._audit = AuditLogRepository(session, scope)

    def list(
        self,
        *,
        scope: str | None,
        namespace: str | None,
        user_id: uuid.UUID | None,
        cursor: str | None,
        limit: int,
    ) -> MemoryList:
        require(self._scope, Permission.MEMORY_READ)
        limit = max(1, min(limit, MAX_PAGE))
        after = decode_time_cursor(cursor) if cursor else None
        rows = self._repo.list(
            scope=scope, namespace=namespace, user_id=user_id, after=after, limit=limit + 1
        )
        page = rows[:limit]
        next_cursor = (
            encode_time_cursor(page[-1].updated_at, page[-1].id) if len(rows) > limit else None
        )
        return MemoryList(
            items=[MemoryEntryResponse.model_validate(_metadata(r)) for r in page],
            next_cursor=next_cursor,
        )

    def _visible(self, entry_id: uuid.UUID) -> MemoryEntry:
        require(self._scope, Permission.MEMORY_READ)
        entry = self._repo.get(entry_id)
        if entry is None:
            raise NotFoundError("memory entry")
        return entry

    def get(self, entry_id: uuid.UUID) -> MemoryEntryDetail:
        entry = self._visible(entry_id)
        return MemoryEntryDetail.model_validate(
            {**_metadata(entry), "value": redact_text(entry.value, truncate=False)}
        )

    def delete(self, entry_id: uuid.UUID) -> None:
        entry = self._visible(entry_id)
        if not self._repo.may_delete(entry):
            raise PermissionDeniedError(f"{self._scope.role.value} may not delete this entry")
        details = {"scope": entry.scope, "namespace": entry.namespace, "key": entry.key}
        self._repo.delete(entry)
        self._audit.record(
            "memory.entry_deleted", "memory_entry", resource_id=entry_id, details=details
        )
        self._session.commit()

    def delete_namespace(self, namespace: str) -> MemoryDeleted:
        require(self._scope, Permission.MEMORY_READ)
        count = self._repo.delete_namespace(namespace)
        self._audit.record(
            "memory.namespace_deleted",
            "memory_entry",
            details={"namespace": namespace, "deleted": count},
        )
        self._session.commit()
        return MemoryDeleted(deleted=count)

    # -- the organization setting ---------------------------------------------------------

    def settings(self) -> MemorySettingsResponse:
        require(self._scope, Permission.MEMORY_READ)
        row = self._repo.settings()
        if row is None:
            return MemorySettingsResponse(
                memory_enabled=False, retention_days=DEFAULT_RETENTION_DAYS
            )
        return MemorySettingsResponse(
            memory_enabled=row.memory_enabled, retention_days=row.retention_days
        )

    def update_settings(self, body: MemorySettingsUpdate) -> MemorySettingsResponse:
        require(self._scope, Permission.MEMORY_MANAGE)
        row = self._repo.save_settings(body.memory_enabled, body.retention_days)
        self._audit.record(
            "memory.settings_updated",
            "memory_settings",
            details={"memory_enabled": row.memory_enabled, "retention_days": row.retention_days},
        )
        self._session.commit()
        return MemorySettingsResponse(
            memory_enabled=row.memory_enabled, retention_days=row.retention_days
        )


__all__ = ["MemoryService", "Role"]
