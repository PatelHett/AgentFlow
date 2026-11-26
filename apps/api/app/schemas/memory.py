import datetime as dt
import uuid
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class MemoryEntryResponse(BaseModel):
    """An entry's metadata: never its value (that is ``MemoryEntryDetail``)."""

    id: uuid.UUID
    scope: str
    namespace: str
    key: str
    size: int
    user_id: uuid.UUID | None  # None: organization-wide
    execution_id: uuid.UUID | None
    provenance: dict[str, Any]
    expires_at: dt.datetime | None
    created_at: dt.datetime
    updated_at: dt.datetime


class MemoryEntryDetail(MemoryEntryResponse):
    value: str  # redacted like other step data (ADR-016)


class MemoryList(BaseModel):
    items: list[MemoryEntryResponse]
    next_cursor: str | None


class MemoryDeleted(BaseModel):
    deleted: int


class MemorySettingsResponse(BaseModel):
    memory_enabled: bool
    retention_days: int


class MemorySettingsUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    memory_enabled: bool | None = None
    retention_days: int | None = Field(default=None, ge=1, le=365)
