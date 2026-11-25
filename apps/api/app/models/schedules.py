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
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, IdMixin, TimestampMixin
from app.models.enums import MissedPolicy, sql_in


class WorkflowSchedule(IdMixin, TimestampMixin, Base):
    """A recurring run of a workflow, mirrored into one Temporal Schedule (ADR-015).

    Deleted schedules are kept (``deleted_at``) so the history of what they ran stays readable;
    only live schedules count for the one-schedule-per-(workflow, name) rule.
    """

    __tablename__ = "workflow_schedules"

    organization_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("organizations.id"))
    workflow_id: Mapped[uuid.UUID]
    workflow_version_id: Mapped[uuid.UUID | None]  # None: the latest version at fire time
    name: Mapped[str] = mapped_column(String(40))
    cron: Mapped[str] = mapped_column(String(200))
    timezone: Mapped[str] = mapped_column(String(64))
    enabled: Mapped[bool] = mapped_column(Boolean, server_default=text("true"))
    missed_policy: Mapped[str] = mapped_column(
        String(20), server_default=MissedPolicy.RUN_ONE.value
    )
    catchup_window_seconds: Mapped[int] = mapped_column(Integer, server_default="86400")
    input: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default=text("'{}'::jsonb"))
    temporal_schedule_id: Mapped[str] = mapped_column(String(255))
    created_by_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    deleted_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True))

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
            name="fk_workflow_schedules_version_workflow_org",
        ),
        UniqueConstraint("id", "organization_id"),
        CheckConstraint(f"missed_policy IN {sql_in(MissedPolicy)}", name="missed_policy_valid"),
        CheckConstraint("catchup_window_seconds > 0", name="catchup_window_positive"),
        # Duplicate prevention: one live schedule per workflow and name in an organization.
        Index(
            "uq_workflow_schedules_live_org_workflow_name",
            "organization_id",
            "workflow_id",
            "name",
            unique=True,
            postgresql_where=text("deleted_at IS NULL"),
        ),
    )
