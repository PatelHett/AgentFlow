import datetime as dt
import uuid
from typing import Any

from pydantic import BaseModel, Field

from workflow_schema import WorkflowGraph


class ProjectCreate(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    description: str | None = None


class ProjectResponse(BaseModel):
    id: uuid.UUID
    name: str
    description: str | None


class WorkflowCreate(BaseModel):
    project_id: uuid.UUID
    name: str = Field(min_length=1, max_length=200)
    description: str | None = None


class WorkflowUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    description: str | None = None
    archived: bool | None = None


class WorkflowResponse(BaseModel):
    id: uuid.UUID
    project_id: uuid.UUID
    name: str
    description: str | None
    archived_at: dt.datetime | None


class VersionCreate(BaseModel):
    """A new version. The definition must be a canonical ADR-005 graph (validated on parse)."""

    definition: WorkflowGraph


class VersionSummary(BaseModel):
    id: uuid.UUID
    workflow_id: uuid.UUID
    version_number: int
    created_at: dt.datetime
    created_by_id: uuid.UUID | None
    created_by_name: str | None = None  # the author's display name (the version history list)


class VersionResponse(VersionSummary):
    definition: dict[str, Any]


class ValidateRequest(BaseModel):
    """A raw definition: invalid graphs (cycles, dangling edges) must be diagnosable."""

    definition: dict[str, Any]
