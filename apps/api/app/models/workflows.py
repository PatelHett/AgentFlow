import datetime as dt
import uuid
from typing import Any

from sqlalchemy import (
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

from app.models.base import Base, CreatedAtMixin, IdMixin, TimestampMixin


class Project(IdMixin, TimestampMixin, Base):
    __tablename__ = "projects"

    organization_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("organizations.id"))
    name: Mapped[str] = mapped_column(String(200))
    description: Mapped[str | None] = mapped_column(Text)

    __table_args__ = (
        UniqueConstraint("organization_id", "name"),
        # Target of composite foreign keys: children prove they share the parent's organization.
        UniqueConstraint("id", "organization_id"),
    )


class Workflow(IdMixin, TimestampMixin, Base):
    __tablename__ = "workflows"

    organization_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("organizations.id"))
    project_id: Mapped[uuid.UUID]
    name: Mapped[str] = mapped_column(String(200))
    description: Mapped[str | None] = mapped_column(Text)
    created_by_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    archived_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True))
    # ADR-029/030: where a clone or an import came from (metadata, not part of the definition)
    origin: Mapped[dict[str, Any] | None] = mapped_column(JSONB)

    __table_args__ = (
        ForeignKeyConstraint(
            ["project_id", "organization_id"], ["projects.id", "projects.organization_id"]
        ),
        # A name is unique per project only while the workflow is live (deleting archives it).
        Index(
            "uq_workflows_project_id_name_live",
            "project_id",
            "name",
            unique=True,
            postgresql_where=text("archived_at IS NULL"),
        ),
        UniqueConstraint("id", "organization_id"),
    )


class WorkflowVersion(IdMixin, CreatedAtMixin, Base):
    """Immutable snapshot of a workflow graph (immutability is enforced by database triggers)."""

    __tablename__ = "workflow_versions"

    organization_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("organizations.id"))
    workflow_id: Mapped[uuid.UUID]
    version_number: Mapped[int] = mapped_column(Integer)
    definition: Mapped[dict[str, Any]] = mapped_column(JSONB)
    created_by_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))

    __table_args__ = (
        ForeignKeyConstraint(
            ["workflow_id", "organization_id"], ["workflows.id", "workflows.organization_id"]
        ),
        UniqueConstraint("workflow_id", "version_number"),
        UniqueConstraint("id", "workflow_id", "organization_id"),
        CheckConstraint("version_number >= 1", name="version_number_positive"),
    )


class WorkflowImport(IdMixin, CreatedAtMixin, Base):
    """An accepted import (ADR-030). ``definition`` is the Bundle graph with ``agent_key``
    placeholders; ``agent_ids`` maps each key to the new Agent. Workflow Version 1 is written when
    a person has published the Agents and finishes the import."""

    __tablename__ = "workflow_imports"

    organization_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("organizations.id"))
    workflow_id: Mapped[uuid.UUID]
    imported_by_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    bundle_hash: Mapped[str] = mapped_column(String(64))
    bundle_schema_version: Mapped[str] = mapped_column(String(10))
    definition: Mapped[dict[str, Any]] = mapped_column(JSONB)
    agent_ids: Mapped[dict[str, Any]] = mapped_column(JSONB)
    workflow_version_id: Mapped[uuid.UUID | None]
    finished_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (
        ForeignKeyConstraint(
            ["workflow_id", "organization_id"], ["workflows.id", "workflows.organization_id"]
        ),
        ForeignKeyConstraint(
            ["workflow_version_id", "workflow_id", "organization_id"],
            [
                "workflow_versions.id",
                "workflow_versions.workflow_id",
                "workflow_versions.organization_id",
            ],
        ),
        UniqueConstraint("workflow_id"),
        UniqueConstraint("id", "organization_id"),
        CheckConstraint(
            "(finished_at IS NULL) = (workflow_version_id IS NULL)",
            name="finished_has_version",
        ),
        Index("ix_workflow_imports_organization_id_created_at", "organization_id", "created_at"),
    )


class WorkflowTemplate(IdMixin, CreatedAtMixin, Base):
    """An organization Template (ADR-029): an ADR-030 Bundle, immutable apart from
    ``published_at`` (a database trigger enforces it)."""

    __tablename__ = "workflow_templates"

    organization_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("organizations.id"))
    name: Mapped[str] = mapped_column(String(200))
    description: Mapped[str] = mapped_column(Text, server_default="")
    bundle: Mapped[dict[str, Any]] = mapped_column(JSONB)
    source_workflow_id: Mapped[uuid.UUID]
    source_workflow_version_id: Mapped[uuid.UUID]
    created_by_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    published_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (
        ForeignKeyConstraint(
            ["source_workflow_version_id", "source_workflow_id", "organization_id"],
            [
                "workflow_versions.id",
                "workflow_versions.workflow_id",
                "workflow_versions.organization_id",
            ],
        ),
        UniqueConstraint("organization_id", "name"),
        UniqueConstraint("id", "organization_id"),
    )
