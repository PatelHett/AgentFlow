"""Memory (ADR-026): keyed notes Agents keep through the four ``memory.*`` Tools, and the
organization's memory setting."""

import datetime as dt
import uuid
from typing import Any

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, IdMixin, TimestampMixin

NAME_CHARS = "^[A-Za-z0-9._:/-]+$"


class OrganizationMemorySetting(TimestampMixin, Base):
    """Memory is opt-in: no row, or ``memory_enabled = false``, means the Tools fail with
    ``MemoryDisabled``. ``retention_days`` is the longest TTL an entry may have."""

    __tablename__ = "organization_memory_settings"

    organization_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("organizations.id"), primary_key=True
    )
    memory_enabled: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    retention_days: Mapped[int] = mapped_column(Integer, server_default=text("90"))
    updated_by_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))

    __table_args__ = (
        CheckConstraint("retention_days BETWEEN 1 AND 365", name="retention_days_valid"),
    )


class MemoryEntry(IdMixin, TimestampMixin, Base):
    __tablename__ = "memory_entries"

    organization_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("organizations.id"))
    scope: Mapped[str] = mapped_column(String(20))
    user_id: Mapped[uuid.UUID | None]  # persistent entries of one member only
    execution_id: Mapped[uuid.UUID | None]  # session entries only
    namespace: Mapped[str] = mapped_column(String(64))
    key: Mapped[str] = mapped_column(String(128))
    value: Mapped[str] = mapped_column(Text)
    provenance: Mapped[dict[str, Any]] = mapped_column(JSONB)
    expires_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (
        ForeignKeyConstraint(
            ["organization_id", "user_id"],
            ["organization_members.organization_id", "organization_members.user_id"],
            name="fk_memory_entries_user_org",
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["execution_id", "organization_id"],
            ["workflow_executions.id", "workflow_executions.organization_id"],
            name="fk_memory_entries_execution_org",
            ondelete="CASCADE",
        ),
        UniqueConstraint("id", "organization_id"),
        CheckConstraint("scope IN ('session', 'persistent')", name="scope"),
        CheckConstraint(
            "(scope = 'session' AND execution_id IS NOT NULL AND user_id IS NULL) "
            "OR (scope = 'persistent' AND execution_id IS NULL AND expires_at IS NOT NULL)",
            name="scope_shape",
        ),
        CheckConstraint(
            f"char_length(namespace) BETWEEN 1 AND 64 AND namespace ~ '{NAME_CHARS}'",
            name="namespace_valid",
        ),
        CheckConstraint(
            f"char_length(key) BETWEEN 1 AND 128 AND key ~ '{NAME_CHARS}'", name="key_valid"
        ),
        CheckConstraint("octet_length(value) BETWEEN 1 AND 8192", name="value_size"),
        Index(
            "uq_memory_entries_session_key",
            "organization_id",
            "execution_id",
            "namespace",
            "key",
            unique=True,
            postgresql_where=text("scope = 'session'"),
        ),
        Index(
            "uq_memory_entries_persistent_user_key",
            "organization_id",
            "user_id",
            "namespace",
            "key",
            unique=True,
            postgresql_where=text("scope = 'persistent' AND user_id IS NOT NULL"),
        ),
        Index(
            "uq_memory_entries_persistent_org_key",
            "organization_id",
            "namespace",
            "key",
            unique=True,
            postgresql_where=text("scope = 'persistent' AND user_id IS NULL"),
        ),
        Index("ix_memory_entries_organization_id_expires_at", "organization_id", "expires_at"),
        Index("ix_memory_entries_execution_id", "execution_id"),
    )
