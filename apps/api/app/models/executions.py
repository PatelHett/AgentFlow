import datetime as dt
import uuid
from typing import Any

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Identity,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    desc,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, CreatedAtMixin, IdMixin, TimestampMixin
from app.models.enums import EventLevel, ExecutionStatus, StepStatus, TriggerType, sql_in


class WorkflowExecution(IdMixin, TimestampMixin, Base):
    __tablename__ = "workflow_executions"

    organization_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("organizations.id"))
    workflow_id: Mapped[uuid.UUID | None]  # None only for a Playground run (ADR-020)
    workflow_version_id: Mapped[uuid.UUID | None]
    agent_id: Mapped[uuid.UUID | None]  # set only for a Playground run
    trigger_type: Mapped[str] = mapped_column(String(20))
    temporal_workflow_id: Mapped[str] = mapped_column(String(255))
    temporal_run_id: Mapped[str | None] = mapped_column(String(255))
    trace_id: Mapped[str | None] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(20), server_default=ExecutionStatus.PENDING.value)
    input: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    output: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    error: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    started_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True))
    created_by_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    # ADR-015: the schedule that produced this run and the instant it was due (None: not scheduled)
    schedule_id: Mapped[uuid.UUID | None]
    scheduled_for: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True))
    # ADR-028: the webhook that started this run (None: not started by a webhook)
    webhook_id: Mapped[uuid.UUID | None]

    __table_args__ = (
        ForeignKeyConstraint(
            ["workflow_id", "organization_id"], ["workflows.id", "workflows.organization_id"]
        ),
        ForeignKeyConstraint(
            ["schedule_id", "organization_id"],
            ["workflow_schedules.id", "workflow_schedules.organization_id"],
            name="fk_workflow_executions_schedule_org",
        ),
        ForeignKeyConstraint(
            ["webhook_id", "organization_id"],
            ["webhooks.id", "webhooks.organization_id"],
            name="fk_workflow_executions_webhook_org",
        ),
        # The version must belong to the same workflow *and* organization as the execution.
        ForeignKeyConstraint(
            ["workflow_version_id", "workflow_id", "organization_id"],
            [
                "workflow_versions.id",
                "workflow_versions.workflow_id",
                "workflow_versions.organization_id",
            ],
            name="fk_workflow_executions_version_workflow_org",
        ),
        ForeignKeyConstraint(
            ["agent_id", "organization_id"],
            ["agent_definitions.id", "agent_definitions.organization_id"],
            name="fk_workflow_executions_agent_org",
        ),
        UniqueConstraint("organization_id", "temporal_workflow_id"),
        UniqueConstraint("id", "organization_id"),
        CheckConstraint(
            "(trigger_type = 'playground' AND workflow_id IS NULL "
            "AND workflow_version_id IS NULL AND agent_id IS NOT NULL) "
            "OR (trigger_type <> 'playground' AND workflow_id IS NOT NULL "
            "AND workflow_version_id IS NOT NULL AND agent_id IS NULL)",
            name="playground_shape",
        ),
        CheckConstraint(f"status IN {sql_in(ExecutionStatus)}", name="status_valid"),
        CheckConstraint(f"trigger_type IN {sql_in(TriggerType)}", name="trigger_type_valid"),
        CheckConstraint(
            "finished_at IS NULL OR (started_at IS NOT NULL AND finished_at >= started_at)",
            name="finished_after_started",
        ),
        Index(
            "ix_workflow_executions_org_workflow_created",
            "organization_id",
            "workflow_id",
            desc("created_at"),
        ),
        Index("ix_workflow_executions_organization_id_status", "organization_id", "status"),
        # History list, date ranges and the usage dashboard (migration 0020)
        Index(
            "ix_workflow_executions_org_created",
            "organization_id",
            desc("created_at"),
            desc("id"),
        ),
        Index(
            "ix_workflow_executions_org_trigger_created",
            "organization_id",
            "trigger_type",
            desc("created_at"),
        ),
        Index(
            "ix_workflow_executions_org_schedule_created",
            "organization_id",
            "schedule_id",
            desc("created_at"),
        ),
    )


class ExecutionStep(IdMixin, TimestampMixin, Base):
    __tablename__ = "execution_steps"

    organization_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("organizations.id"))
    execution_id: Mapped[uuid.UUID]
    node_id: Mapped[str] = mapped_column(String(200))
    attempt: Mapped[int] = mapped_column(Integer, server_default="1")
    status: Mapped[str] = mapped_column(String(20), server_default=StepStatus.PENDING.value)
    input: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    output: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    error: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    details: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    started_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (
        ForeignKeyConstraint(
            ["execution_id", "organization_id"],
            ["workflow_executions.id", "workflow_executions.organization_id"],
            name="fk_execution_steps_execution_org",
        ),
        UniqueConstraint("execution_id", "node_id", "attempt"),
        CheckConstraint("attempt >= 1", name="attempt_positive"),
        CheckConstraint(f"status IN {sql_in(StepStatus)}", name="status_valid"),
        CheckConstraint(
            "finished_at IS NULL OR (started_at IS NOT NULL AND finished_at >= started_at)",
            name="finished_after_started",
        ),
    )


class ExecutionEvent(IdMixin, CreatedAtMixin, Base):
    """Append-only structured log / status-change record of an execution (ADR-016).

    ``seq`` is a database-assigned, strictly increasing number: the pagination and SSE resume
    cursor. Immutable via database triggers (see migration 0006).
    """

    __tablename__ = "execution_events"

    seq: Mapped[int] = mapped_column(BigInteger, Identity())
    organization_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("organizations.id"))
    execution_id: Mapped[uuid.UUID]
    node_id: Mapped[str | None] = mapped_column(String(200))
    attempt: Mapped[int | None] = mapped_column(Integer)
    kind: Mapped[str] = mapped_column(String(50))
    level: Mapped[str] = mapped_column(String(10), server_default=EventLevel.INFO.value)
    message: Mapped[str] = mapped_column(Text)
    data: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    trace_id: Mapped[str | None] = mapped_column(String(64))

    __table_args__ = (
        ForeignKeyConstraint(
            ["execution_id", "organization_id"],
            ["workflow_executions.id", "workflow_executions.organization_id"],
            name="fk_execution_events_execution_org",
        ),
        UniqueConstraint("seq"),
        CheckConstraint(f"level IN {sql_in(EventLevel)}", name="level_valid"),
        CheckConstraint("attempt IS NULL OR attempt >= 1", name="attempt_positive"),
        Index("ix_execution_events_org_execution_seq", "organization_id", "execution_id", "seq"),
    )


class ExecutionStreamConnection(IdMixin, CreatedAtMixin, Base):
    """One open (or recently open) SSE stream (ADR-016).

    It is the concurrency slot (counted per user and per organization until ``closed_at`` or
    ``expires_at``) and, for stream-token streams, the record that the token's ``jti`` was used:
    the unique ``jti`` makes a stream token single use even across API processes.
    """

    __tablename__ = "execution_stream_connections"

    organization_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("organizations.id"))
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    execution_id: Mapped[uuid.UUID]
    jti: Mapped[str | None] = mapped_column(String(64))
    expires_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True))
    closed_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (
        UniqueConstraint("jti"),
        Index(
            "ix_execution_stream_connections_organization_id_user_id", "organization_id", "user_id"
        ),
    )
