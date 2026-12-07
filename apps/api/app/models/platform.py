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
    LargeBinary,
    String,
    Text,
    UniqueConstraint,
    desc,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, CreatedAtMixin, IdMixin, TimestampMixin
from app.models.enums import ActorType, ApprovalStatus, ConnectionStatus, LLMProviderType, sql_in


class AgentDefinition(IdMixin, TimestampMixin, Base):
    __tablename__ = "agent_definitions"

    organization_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("organizations.id"))
    name: Mapped[str] = mapped_column(String(200))
    description: Mapped[str | None] = mapped_column(Text)
    config: Mapped[dict[str, Any]] = mapped_column(JSONB)
    created_by_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    # ADR-020: ``config`` is the one editable Draft; ``revision`` guards it (optimistic concurrency)
    revision: Mapped[int] = mapped_column(Integer, server_default="1")
    status: Mapped[str] = mapped_column(String(20), server_default="active")
    # ADR-029/030: where the Agent came from, and the flag "imported, review before running"
    source: Mapped[str | None] = mapped_column(String(100))
    imported_unreviewed: Mapped[bool] = mapped_column(server_default=text("false"))

    __table_args__ = (
        UniqueConstraint("organization_id", "name"),
        UniqueConstraint("id", "organization_id"),
        CheckConstraint("status IN ('active', 'archived')", name="status_valid"),
        CheckConstraint("revision >= 1", name="revision_positive"),
    )


class AgentVersion(IdMixin, CreatedAtMixin, Base):
    """Immutable, numbered snapshot of an Agent Draft (ADR-020; database triggers forbid
    UPDATE, DELETE and TRUNCATE)."""

    __tablename__ = "agent_versions"

    organization_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("organizations.id"))
    agent_id: Mapped[uuid.UUID]
    version: Mapped[int] = mapped_column(Integer)
    config: Mapped[dict[str, Any]] = mapped_column(JSONB)
    published_by_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    change_note: Mapped[str | None] = mapped_column(String(500))

    __table_args__ = (
        ForeignKeyConstraint(
            ["agent_id", "organization_id"],
            ["agent_definitions.id", "agent_definitions.organization_id"],
        ),
        UniqueConstraint("agent_id", "version"),
        UniqueConstraint("id", "organization_id"),
        CheckConstraint("version >= 1", name="version_positive"),
    )


class IntegrationConnection(IdMixin, TimestampMixin, Base):
    """A connected external account. Only ciphertext is stored; encryption lives in ADR-013."""

    __tablename__ = "integration_connections"

    organization_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("organizations.id"))
    connected_by_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    provider: Mapped[str] = mapped_column(String(50))
    external_account_id: Mapped[str] = mapped_column(String(320))
    status: Mapped[str] = mapped_column(String(20), server_default=ConnectionStatus.ACTIVE.value)
    scopes: Mapped[list[str]] = mapped_column(JSONB, server_default=text("'[]'::jsonb"))
    encrypted_credentials: Mapped[bytes] = mapped_column(LargeBinary)
    encryption_key_id: Mapped[str] = mapped_column(String(100))
    details: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    last_checked_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (
        # ADR-033: a connection is personal (``connected_by_id`` is its owner), so two people may
        # each connect the same mailbox without taking over each other's connection.
        UniqueConstraint(
            "organization_id",
            "provider",
            "external_account_id",
            "connected_by_id",
            name="uq_integration_connections_org_provider_account_owner",
        ),
        UniqueConstraint("id", "organization_id"),
        CheckConstraint(f"status IN {sql_in(ConnectionStatus)}", name="status_valid"),
    )


class OrganizationGoogleApp(IdMixin, TimestampMixin, Base):
    """The organization's one Google OAuth app (ADR-033). The client secret is stored only as
    ciphertext (ADR-013 cipher) and is write-only: no API response, audit entry or log has it."""

    __tablename__ = "organization_google_apps"

    organization_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("organizations.id"))
    client_id: Mapped[str] = mapped_column(String(300))
    encrypted_client_secret: Mapped[bytes] = mapped_column(LargeBinary)
    encryption_key_id: Mapped[str] = mapped_column(String(100))
    public_base_url: Mapped[str] = mapped_column(String(500))
    updated_by_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))

    __table_args__ = (UniqueConstraint("organization_id"),)


class OrganizationToolGrant(IdMixin, TimestampMixin, Base):
    """An organization-level grant (ADR-012): the organization has enabled one registered tool.
    Default-deny: a tool without a row here cannot run for the organization."""

    __tablename__ = "organization_tool_grants"

    organization_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("organizations.id"))
    tool_name: Mapped[str] = mapped_column(String(100))
    granted_by_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))

    __table_args__ = (
        UniqueConstraint("organization_id", "tool_name"),
        UniqueConstraint("id", "organization_id"),
    )


class ToolIdempotencyRecord(IdMixin, CreatedAtMixin, Base):
    """The stored result of an idempotent tool call, so a repeated call repeats no side effect."""

    __tablename__ = "tool_idempotency_records"

    organization_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("organizations.id"))
    tool_name: Mapped[str] = mapped_column(String(100))
    idempotency_key: Mapped[str] = mapped_column(String(200))
    request_hash: Mapped[str] = mapped_column(String(64))
    result: Mapped[dict[str, Any]] = mapped_column(JSONB)

    __table_args__ = (
        UniqueConstraint(
            "organization_id",
            "tool_name",
            "idempotency_key",
            name="uq_tool_idempotency_org_tool_key",
        ),
    )


class ApprovalRequest(IdMixin, TimestampMixin, Base):
    __tablename__ = "approval_requests"

    organization_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("organizations.id"))
    execution_id: Mapped[uuid.UUID]
    node_id: Mapped[str] = mapped_column(String(200))
    status: Mapped[str] = mapped_column(String(20), server_default=ApprovalStatus.PENDING.value)
    requested_action: Mapped[dict[str, Any]] = mapped_column(JSONB)
    context: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    expires_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True))
    decided_by_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    decided_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True))
    decision_comment: Mapped[str | None] = mapped_column(Text)
    # ADR-014: who asked, which Tool call an approval is bound to, and when the grant was used.
    requested_by_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    tool_name: Mapped[str | None] = mapped_column(String(100))
    arguments_digest: Mapped[str | None] = mapped_column(String(64))
    consumed_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (
        ForeignKeyConstraint(
            ["execution_id", "organization_id"],
            ["workflow_executions.id", "workflow_executions.organization_id"],
            name="fk_approval_requests_execution_org",
        ),
        CheckConstraint("(tool_name IS NULL) = (arguments_digest IS NULL)", name="tool_binding"),
        CheckConstraint(
            "consumed_at IS NULL OR status = 'approved'", name="consumed_only_when_approved"
        ),
        Index(
            "ix_approval_requests_org_status_created",
            "organization_id",
            "status",
            text("created_at DESC"),
        ),
        CheckConstraint(f"status IN {sql_in(ApprovalStatus)}", name="status_valid"),
        # Named so it sorts after status_valid: Postgres checks constraints alphabetically.
        CheckConstraint(
            "(status = 'pending' AND decided_at IS NULL AND decided_by_id IS NULL)"
            " OR (status IN ('approved', 'rejected')"
            "     AND decided_at IS NOT NULL AND decided_by_id IS NOT NULL)"
            " OR (status = 'expired' AND decided_at IS NOT NULL AND decided_by_id IS NULL)",
            name="valid_decision",
        ),
        Index(
            "uq_approval_requests_pending_execution_node",
            "execution_id",
            "node_id",
            unique=True,
            postgresql_where=text("status = 'pending'"),
        ),
        Index("ix_approval_requests_org_created", "organization_id", "created_at"),
        Index(
            "ix_approval_requests_pending_expiry",
            "organization_id",
            "expires_at",
            postgresql_where=text("status = 'pending'"),
        ),
    )


class OrganizationApprovalSetting(TimestampMixin, Base):
    """How approvals work in one organization. No row means the defaults: the requester of an
    approval never decides it while another Owner or Admin could (separation of duties)."""

    __tablename__ = "organization_approval_settings"

    organization_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("organizations.id"), primary_key=True
    )
    # On: an Owner or Admin may approve a run they started; the audit record says self_approved.
    owners_may_self_approve: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    updated_by_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))


class AuditLog(IdMixin, CreatedAtMixin, Base):
    """Append-only record of security-relevant actions (immutable via database triggers)."""

    __tablename__ = "audit_logs"

    organization_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("organizations.id"))
    actor_user_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    actor_type: Mapped[str] = mapped_column(String(20))
    action: Mapped[str] = mapped_column(String(100))
    resource_type: Mapped[str] = mapped_column(String(100))
    resource_id: Mapped[uuid.UUID | None]
    details: Mapped[dict[str, Any] | None] = mapped_column(JSONB)

    __table_args__ = (
        CheckConstraint(f"actor_type IN {sql_in(ActorType)}", name="actor_type_valid"),
        Index("ix_audit_logs_organization_id_created_at", "organization_id", desc("created_at")),
        Index(
            "ix_audit_logs_organization_id_resource_type_resource_id",
            "organization_id",
            "resource_type",
            "resource_id",
        ),
    )


class LLMProviderConfig(IdMixin, TimestampMixin, Base):
    """An organization's LLM provider (ADR-023). The API key is stored only as ciphertext (ADR-013
    cipher, with its key id) and is write-only: no API response, audit entry or log carries it."""

    __tablename__ = "llm_provider_configs"

    organization_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("organizations.id"))
    name: Mapped[str] = mapped_column(String(100))
    type: Mapped[str] = mapped_column(String(30))
    base_url: Mapped[str | None] = mapped_column(String(500))
    default_model: Mapped[str | None] = mapped_column(String(200))
    encrypted_api_key: Mapped[bytes | None] = mapped_column(LargeBinary)
    encryption_key_id: Mapped[str | None] = mapped_column(String(100))
    is_default: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    enabled: Mapped[bool] = mapped_column(Boolean, server_default=text("true"))
    created_by_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    updated_by_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))

    __table_args__ = (
        UniqueConstraint("organization_id", "name"),
        UniqueConstraint("id", "organization_id"),
        CheckConstraint(f"type IN {sql_in(LLMProviderType)}", name="type_valid"),
        CheckConstraint(
            "(encrypted_api_key IS NULL) = (encryption_key_id IS NULL)", name="key_has_key_id"
        ),
        Index(
            "uq_llm_provider_configs_one_default",
            "organization_id",
            unique=True,
            postgresql_where=text("is_default"),
        ),
    )
