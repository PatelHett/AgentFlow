"""Organization-scoped repositories.

Every query is filtered by the organization of an `OrgScope`, and new rows always take their
organization from the scope. A scope can only be obtained through
`IdentityRepository.open_scope`, which verifies membership, so an organization id supplied by a
client is never trusted on its own.
"""

import datetime as dt
import uuid
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from typing import Any, ClassVar

from sqlalchemy import (
    ColumnElement,
    Select,
    String,
    and_,
    case,
    cast,
    func,
    literal_column,
    or_,
    select,
)
from sqlalchemy.orm import InstrumentedAttribute, Session, defer

from app.models import (
    AgentDefinition,
    ApprovalRequest,
    AuditLog,
    Base,
    ExecutionEvent,
    ExecutionStep,
    IntegrationConnection,
    LLMProviderConfig,
    OrganizationApprovalSetting,
    OrganizationGoogleApp,
    OrganizationToolGrant,
    Project,
    Workflow,
    WorkflowExecution,
    WorkflowSchedule,
    WorkflowVersion,
)
from app.models.enums import ActorType, Role

PROTECTED_FIELDS = frozenset({"id", "organization_id"})


def escape_like(text: str) -> str:
    """``text`` with the LIKE wildcards escaped (backslash is the escape character)."""
    return text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


@dataclass(frozen=True)
class ExecutionFilters:
    """Execution history filters beyond status and workflow. ``created_to`` is exclusive."""

    trigger_type: str | None = None
    created_from: dt.datetime | None = None
    created_to: dt.datetime | None = None
    search: str | None = None


@dataclass(frozen=True)
class OrgScope:
    """The organization a request is allowed to act on, and who is acting."""

    organization_id: uuid.UUID
    user_id: uuid.UUID
    role: Role


class AppendOnlyRepository[M: Base]:
    """Read and insert access to one entity type within one organization."""

    model: type[M]

    def __init__(self, session: Session, scope: OrgScope) -> None:
        self.session = session
        self.scope = scope

    def _column(self, name: str) -> InstrumentedAttribute[Any]:
        column: InstrumentedAttribute[Any] = getattr(self.model, name)
        return column

    def _scoped(self) -> Select[tuple[M]]:
        return select(self.model).where(
            self._column("organization_id") == self.scope.organization_id
        )

    def _ordering(self) -> Sequence[Any]:  # noqa: ANN401 - column or ordering expressions
        return (self._column("created_at"), self._column("id"))

    def get(self, row_id: uuid.UUID) -> M | None:
        return self.session.scalars(
            self._scoped().where(self._column("id") == row_id)
        ).one_or_none()

    def list(self, *, limit: int = 100, offset: int = 0) -> Sequence[M]:
        query = self._scoped().order_by(*self._ordering()).limit(limit).offset(offset)
        return self.session.scalars(query).all()

    def add(self, **fields: Any) -> M:  # noqa: ANN401 - column values are heterogeneous
        if "organization_id" in fields:
            raise ValueError("organization_id is taken from the scope and cannot be supplied")
        row = self.model(organization_id=self.scope.organization_id, **fields)
        self.session.add(row)
        self.session.flush()
        return row


class ScopedRepository[M: Base](AppendOnlyRepository[M]):
    """Adds update and delete for entities that are allowed to change."""

    def update(self, row_id: uuid.UUID, **changes: Any) -> M | None:  # noqa: ANN401
        forbidden = PROTECTED_FIELDS & changes.keys()
        if forbidden:
            raise ValueError(f"cannot change {', '.join(sorted(forbidden))}")
        row = self.get(row_id)
        if row is None:
            return None
        for name, value in changes.items():
            setattr(row, name, value)
        self.session.flush()
        return row

    def delete(self, row_id: uuid.UUID) -> bool:
        row = self.get(row_id)
        if row is None:
            return False
        self.session.delete(row)
        self.session.flush()
        return True


class ProjectRepository(ScopedRepository[Project]):
    model = Project


class WorkflowRepository(ScopedRepository[Workflow]):
    model = Workflow


class AgentDefinitionRepository(ScopedRepository[AgentDefinition]):
    model = AgentDefinition


class IntegrationConnectionRepository(ScopedRepository[IntegrationConnection]):
    model = IntegrationConnection

    def find_account(
        self, provider: str, external_account_id: str, owner_id: uuid.UUID
    ) -> IntegrationConnection | None:
        """The OWNER's connection of this account: another person's is a different row."""
        return self.session.scalars(
            self._scoped().where(
                IntegrationConnection.provider == provider,
                IntegrationConnection.external_account_id == external_account_id,
                IntegrationConnection.connected_by_id == owner_id,
            )
        ).one_or_none()

    def owned_by(
        self, owner_id: uuid.UUID, *, limit: int = 1000
    ) -> Sequence[IntegrationConnection]:
        return self.session.scalars(
            self._scoped()
            .where(IntegrationConnection.connected_by_id == owner_id)
            .order_by(*self._ordering())
            .limit(limit)
        ).all()


class OrganizationGoogleAppRepository(ScopedRepository[OrganizationGoogleApp]):
    """The organization's single Google OAuth app (ADR-033)."""

    model = OrganizationGoogleApp

    def current(self) -> OrganizationGoogleApp | None:
        return self.session.scalars(self._scoped()).one_or_none()


class WorkflowExecutionRepository(ScopedRepository[WorkflowExecution]):
    model = WorkflowExecution

    def page(
        self,
        *,
        limit: int,
        after: tuple[dt.datetime, uuid.UUID] | None = None,
        status: str | None = None,
        workflow_id: uuid.UUID | None = None,
        filters: ExecutionFilters | None = None,
    ) -> Sequence[WorkflowExecution]:
        """Newest first, keyset-paginated; ``limit`` + 1 rows tell the caller if more exist.

        Every filter is a plain ``WHERE`` on the same ordered query, so the cursor (created_at,
        id) of the last row stays a correct resume point whatever the filters are."""
        query = self._scoped()
        if status is not None:
            query = query.where(WorkflowExecution.status == status)
        if workflow_id is not None:
            query = query.where(WorkflowExecution.workflow_id == workflow_id)
        if filters is not None:
            query = self._filtered(query, filters)
        if after is not None:
            created, row_id = after
            query = query.where(
                or_(
                    WorkflowExecution.created_at < created,
                    and_(WorkflowExecution.created_at == created, WorkflowExecution.id < row_id),
                )
            )
        query = query.order_by(WorkflowExecution.created_at.desc(), WorkflowExecution.id.desc())
        return self.session.scalars(query.limit(limit + 1)).all()

    def _filtered(
        self, query: Select[tuple[WorkflowExecution]], filters: ExecutionFilters
    ) -> Select[tuple[WorkflowExecution]]:
        if filters.trigger_type is not None:
            query = query.where(WorkflowExecution.trigger_type == filters.trigger_type)
        if filters.created_from is not None:
            query = query.where(WorkflowExecution.created_at >= filters.created_from)
        if filters.created_to is not None:
            query = query.where(WorkflowExecution.created_at < filters.created_to)
        if filters.search:
            # Metadata only: the workflow's name and the failure reason (the error's message and
            # type, which the worker redacts before it stores them). Inputs, outputs and Step
            # payloads are never searched: they can hold private mail content, and a substring
            # search over them would let a reader probe text the views redact.
            pattern = f"%{escape_like(filters.search)}%"
            named = select(Workflow.id).where(
                Workflow.organization_id == self.scope.organization_id,
                Workflow.name.ilike(pattern, escape="\\"),
            )
            query = query.where(
                or_(
                    WorkflowExecution.workflow_id.in_(named),
                    WorkflowExecution.error["message"].astext.ilike(pattern, escape="\\"),
                    WorkflowExecution.error["type"].astext.ilike(pattern, escape="\\"),
                )
            )
        return query

    def status_of(self, execution_id: uuid.UUID) -> str | None:
        """The current status straight from the database (never from the identity map)."""
        return self.session.scalar(
            select(WorkflowExecution.status).where(
                WorkflowExecution.organization_id == self.scope.organization_id,
                WorkflowExecution.id == execution_id,
            )
        )

    def list_for_schedule(
        self, schedule_id: uuid.UUID, *, limit: int, offset: int
    ) -> Sequence[WorkflowExecution]:
        """Runs of one schedule, most recently due first (manual runs sort by creation time)."""
        due = func.coalesce(WorkflowExecution.scheduled_for, WorkflowExecution.created_at)
        query = (
            self._scoped()
            .where(WorkflowExecution.schedule_id == schedule_id)
            .order_by(due.desc(), WorkflowExecution.id.desc())
            .limit(limit)
            .offset(offset)
        )
        return self.session.scalars(query).all()


class ExecutionStepRepository(ScopedRepository[ExecutionStep]):
    model = ExecutionStep

    def list_for_execution(self, execution_id: uuid.UUID) -> Sequence[ExecutionStep]:
        query = (
            self._scoped()
            .where(ExecutionStep.execution_id == execution_id)
            .order_by(ExecutionStep.created_at, ExecutionStep.node_id, ExecutionStep.attempt)
        )
        return self.session.scalars(query).all()

    def summaries_for_execution(
        self, execution_id: uuid.UUID, *, limit: int
    ) -> Sequence[tuple[ExecutionStep, int | None, int | None, dict[str, Any]]]:
        """Steps without their payloads (ADR-032): each row is (step, input bytes, output bytes,
        the few ``details`` keys the Timeline needs). ``input``/``output``/``details`` are not
        loaded, so an Execution of many large Steps stays cheap to list."""
        keys = (
            *("model", "skip_reason", "parent_step_id", "iteration_index", "iteration_total"),
            *("branch", "join", "for_each"),
            *("llm_calls", "prompt_tokens", "completion_tokens", "estimated_cost_usd"),
            *("llm_correlation_ids", "trace_id"),
        )
        columns = [ExecutionStep.details[k].label(k) for k in keys]
        calls = func.jsonb_array_length(
            func.coalesce(
                case(
                    (
                        func.jsonb_typeof(ExecutionStep.details["tool_calls"]) == "array",
                        ExecutionStep.details["tool_calls"],
                    ),
                    else_=literal_column("'[]'::jsonb"),
                ),
                literal_column("'[]'::jsonb"),
            )
        ).label("tool_call_count")
        would = func.coalesce(
            func.jsonb_path_exists(
                ExecutionStep.details,
                literal_column("'$.tool_calls[*] ? (@.would_have_called == true)'::jsonpath"),
            ),
            False,
        ).label("would_have_called")
        query = (
            select(
                ExecutionStep,
                func.octet_length(cast(ExecutionStep.input, String)),
                func.octet_length(cast(ExecutionStep.output, String)),
                calls,
                would,
                *columns,
            )
            .options(
                defer(ExecutionStep.input),
                defer(ExecutionStep.output),
                defer(ExecutionStep.details),
            )
            .where(
                ExecutionStep.organization_id == self.scope.organization_id,
                ExecutionStep.execution_id == execution_id,
            )
            .order_by(ExecutionStep.created_at, ExecutionStep.node_id, ExecutionStep.attempt)
            .limit(limit)
        )
        rows = []
        for row in self.session.execute(query):
            lite = {k: v for k, v in zip(keys, row[5:], strict=True) if v is not None}
            lite["tool_call_count"] = row[3]
            lite["would_have_called"] = row[4]
            rows.append((row[0], row[1], row[2], lite))
        return rows

    def count_for_execution(self, execution_id: uuid.UUID) -> int:
        return (
            self.session.scalar(
                select(func.count())
                .select_from(ExecutionStep)
                .where(
                    ExecutionStep.organization_id == self.scope.organization_id,
                    ExecutionStep.execution_id == execution_id,
                )
            )
            or 0
        )

    def page_for_execution(
        self,
        execution_id: uuid.UUID,
        *,
        limit: int,
        after: tuple[dt.datetime, uuid.UUID] | None = None,
        node_id: str | None = None,
    ) -> Sequence[ExecutionStep]:
        """Oldest first (attempts of a node in order), keyset-paginated, ``limit`` + 1 rows."""
        query = self._scoped().where(ExecutionStep.execution_id == execution_id)
        if node_id is not None:
            query = query.where(ExecutionStep.node_id == node_id)
        if after is not None:
            created, row_id = after
            query = query.where(
                or_(
                    ExecutionStep.created_at > created,
                    and_(ExecutionStep.created_at == created, ExecutionStep.id > row_id),
                )
            )
        query = query.order_by(ExecutionStep.created_at, ExecutionStep.id)
        return self.session.scalars(query.limit(limit + 1)).all()

    def details_for(self, execution_ids: Iterable[uuid.UUID]) -> Sequence[tuple[uuid.UUID, Any]]:
        """(execution id, details) of every step that has details, for usage aggregation."""
        query = select(ExecutionStep.execution_id, ExecutionStep.details).where(
            ExecutionStep.organization_id == self.scope.organization_id,
            ExecutionStep.execution_id.in_(list(execution_ids)),
            ExecutionStep.details.is_not(None),
        )
        return [(row[0], row[1]) for row in self.session.execute(query)]


class ExecutionEventRepository(AppendOnlyRepository[ExecutionEvent]):
    """Append-only structured logs and status changes; ``seq`` is the pagination cursor."""

    model = ExecutionEvent

    def last_seq(self, execution_id: uuid.UUID) -> int:
        """The highest committed ``seq`` of the execution (0 when it has no events yet)."""
        return (
            self.session.scalar(
                select(func.max(ExecutionEvent.seq)).where(
                    ExecutionEvent.organization_id == self.scope.organization_id,
                    ExecutionEvent.execution_id == execution_id,
                )
            )
            or 0
        )

    def after(
        self,
        execution_id: uuid.UUID,
        seq: int,
        *,
        limit: int,
        level: str | None = None,
        node_id: str | None = None,
    ) -> Sequence[ExecutionEvent]:
        query = self._scoped().where(
            ExecutionEvent.execution_id == execution_id, ExecutionEvent.seq > seq
        )
        if level is not None:
            query = query.where(ExecutionEvent.level == level)
        if node_id is not None:
            query = query.where(ExecutionEvent.node_id == node_id)
        return self.session.scalars(query.order_by(ExecutionEvent.seq).limit(limit + 1)).all()


class ApprovalRequestRepository(AppendOnlyRepository[ApprovalRequest]):
    """Approval history is immutable (ADR-014): no delete, and decisions are set on the locked row
    returned by ``get_for_update`` (the database trigger refuses anything else)."""

    model = ApprovalRequest

    def get_for_update(self, row_id: uuid.UUID) -> ApprovalRequest | None:
        """The row under a lock held until the transaction ends: concurrent decisions queue up
        here, so exactly one of them sees the request as pending."""
        return self.session.scalars(
            self._scoped().where(ApprovalRequest.id == row_id).with_for_update()
        ).one_or_none()

    def page(
        self,
        *,
        limit: int,
        status: str | None,
        not_expired_at: dt.datetime | None,
        after: tuple[dt.datetime, uuid.UUID] | None = None,
        statuses: Iterable[str] | None = None,
        lapsed_pending_at: dt.datetime | None = None,
    ) -> Sequence[ApprovalRequest]:
        """Newest first, keyset-paginated. With ``not_expired_at`` a pending request whose expiry
        has passed is left out (it can no longer be decided). ``statuses`` matches any of several
        stored statuses; with ``lapsed_pending_at`` a pending request past its expiry at that time
        also matches (it is expired, even before the worker settles it)."""
        r = ApprovalRequest
        query = self._scoped()
        if status is not None:
            query = query.where(r.status == status)
        if statuses is not None:
            matches: ColumnElement[bool] = r.status.in_(list(statuses))
            if lapsed_pending_at is not None:
                matches = or_(
                    matches, and_(r.status == "pending", r.expires_at <= lapsed_pending_at)
                )
            query = query.where(matches)
        if not_expired_at is not None:
            query = query.where(r.expires_at > not_expired_at)
        if after is not None:
            created, row_id = after
            query = query.where(
                or_(
                    ApprovalRequest.created_at < created,
                    and_(ApprovalRequest.created_at == created, ApprovalRequest.id < row_id),
                )
            )
        query = query.order_by(ApprovalRequest.created_at.desc(), ApprovalRequest.id.desc())
        return self.session.scalars(query.limit(limit + 1)).all()


class ApprovalSettingRepository:
    """The organization's approval settings: one row per organization, created on first change."""

    def __init__(self, session: Session, scope: OrgScope) -> None:
        self.session = session
        self.scope = scope

    def get(self) -> OrganizationApprovalSetting | None:
        return self.session.get(OrganizationApprovalSetting, self.scope.organization_id)

    def save(self, owners_may_self_approve: bool) -> OrganizationApprovalSetting:
        row = self.get()
        if row is None:
            row = OrganizationApprovalSetting(organization_id=self.scope.organization_id)
            self.session.add(row)
        row.owners_may_self_approve = owners_may_self_approve
        row.updated_by_id = self.scope.user_id
        self.session.flush()
        return row


@dataclass(frozen=True)
class ExecutionOrigin:
    """Where an Execution came from, for listing: its workflow and its version's graph."""

    workflow_id: uuid.UUID | None
    workflow_name: str | None
    definition: dict[str, Any] | None


def execution_origins(
    session: Session, scope: OrgScope, execution_ids: Iterable[uuid.UUID]
) -> dict[uuid.UUID, ExecutionOrigin]:
    """The workflow and version graph of each Execution, in one query, org-scoped."""
    ids = list(set(execution_ids))
    if not ids:
        return {}
    rows = session.execute(
        select(
            WorkflowExecution.id,
            Workflow.id,
            Workflow.name,
            WorkflowVersion.definition,
        )
        .select_from(WorkflowExecution)
        .outerjoin(
            Workflow,
            and_(
                Workflow.id == WorkflowExecution.workflow_id,
                Workflow.organization_id == scope.organization_id,
            ),
        )
        .outerjoin(
            WorkflowVersion,
            and_(
                WorkflowVersion.id == WorkflowExecution.workflow_version_id,
                WorkflowVersion.organization_id == scope.organization_id,
            ),
        )
        .where(
            WorkflowExecution.organization_id == scope.organization_id,
            WorkflowExecution.id.in_(ids),
        )
    ).all()
    return {
        execution_id: ExecutionOrigin(workflow_id, name, definition)
        for execution_id, workflow_id, name, definition in rows
    }


class WorkflowVersionRepository(AppendOnlyRepository[WorkflowVersion]):
    """Versions are immutable snapshots: this repository can only add and read them."""

    model = WorkflowVersion

    def create_next(self, workflow_id: uuid.UUID, definition: dict[str, Any]) -> WorkflowVersion:
        # Lock the workflow row so concurrent writers get distinct, sequential numbers.
        locked = self.session.scalars(
            select(Workflow)
            .where(
                Workflow.id == workflow_id,
                Workflow.organization_id == self.scope.organization_id,
            )
            .with_for_update()
        ).one_or_none()
        if locked is None:
            raise LookupError(f"workflow {workflow_id} not found in this organization")
        latest = self.session.scalar(
            select(func.coalesce(func.max(WorkflowVersion.version_number), 0)).where(
                WorkflowVersion.workflow_id == workflow_id
            )
        )
        return self.add(
            workflow_id=workflow_id,
            version_number=(latest or 0) + 1,
            definition=definition,
            created_by_id=self.scope.user_id,
        )

    def get_by_number(self, workflow_id: uuid.UUID, version_number: int) -> WorkflowVersion | None:
        return self.session.scalars(
            self._scoped().where(
                WorkflowVersion.workflow_id == workflow_id,
                WorkflowVersion.version_number == version_number,
            )
        ).one_or_none()

    def latest_for_workflow(self, workflow_id: uuid.UUID) -> WorkflowVersion | None:
        query = (
            self._scoped()
            .where(WorkflowVersion.workflow_id == workflow_id)
            .order_by(WorkflowVersion.version_number.desc())
            .limit(1)
        )
        return self.session.scalars(query).one_or_none()

    def list_for_workflow(self, workflow_id: uuid.UUID) -> Sequence[WorkflowVersion]:
        query = (
            self._scoped()
            .where(WorkflowVersion.workflow_id == workflow_id)
            .order_by(WorkflowVersion.version_number)
        )
        return self.session.scalars(query).all()


class ToolGrantRepository(ScopedRepository[OrganizationToolGrant]):
    """Which registered tools this organization has enabled (ADR-012)."""

    model = OrganizationToolGrant

    def names(self) -> frozenset[str]:
        rows = self.session.scalars(self._scoped()).all()
        return frozenset(row.tool_name for row in rows)

    def find(self, tool_name: str) -> OrganizationToolGrant | None:
        return self.session.scalars(
            self._scoped().where(OrganizationToolGrant.tool_name == tool_name)
        ).one_or_none()


class AuditLogRepository(AppendOnlyRepository[AuditLog]):
    """Append-only audit trail, listed newest first."""

    model = AuditLog

    ACTOR: ClassVar[str] = ActorType.USER.value

    def _ordering(self) -> Sequence[Any]:  # noqa: ANN401 - column or ordering expressions
        return (self._column("created_at").desc(), self._column("id").desc())

    def record(
        self,
        action: str,
        resource_type: str,
        *,
        resource_id: uuid.UUID | None = None,
        details: dict[str, Any] | None = None,
    ) -> AuditLog:
        return self.add(
            actor_user_id=self.scope.user_id,
            actor_type=self.ACTOR,
            action=action,
            resource_type=resource_type,
            resource_id=resource_id,
            details=details,
        )


class WorkflowScheduleRepository(ScopedRepository[WorkflowSchedule]):
    """Live schedules only: a deleted schedule is invisible (its history stays in executions)."""

    model = WorkflowSchedule

    def _scoped(self) -> Select[tuple[WorkflowSchedule]]:
        return super()._scoped().where(WorkflowSchedule.deleted_at.is_(None))

    def list_for_workflow(self, workflow_id: uuid.UUID | None) -> Sequence[WorkflowSchedule]:
        query = self._scoped().order_by(WorkflowSchedule.created_at, WorkflowSchedule.id)
        if workflow_id is not None:
            query = query.where(WorkflowSchedule.workflow_id == workflow_id)
        return self.session.scalars(query).all()

    def get_for_update(self, row_id: uuid.UUID) -> WorkflowSchedule | None:
        """The live schedule, locked (FOR UPDATE) until the transaction ends, so concurrent
        edits of one schedule are serialized and each sees the other's result."""
        return self.session.scalars(
            self._scoped()
            .where(self._column("id") == row_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        ).one_or_none()

    def find(self, workflow_id: uuid.UUID, name: str) -> WorkflowSchedule | None:
        return self.session.scalars(
            self._scoped().where(
                WorkflowSchedule.workflow_id == workflow_id, WorkflowSchedule.name == name
            )
        ).one_or_none()


class LLMProviderConfigRepository(ScopedRepository[LLMProviderConfig]):
    """An organization's LLM providers (ADR-023), by name."""

    model = LLMProviderConfig

    def _ordering(self) -> Sequence[Any]:  # noqa: ANN401 - column or ordering expressions
        return (self._column("name"), self._column("id"))

    def find_by_name(self, name: str) -> LLMProviderConfig | None:
        return self.session.scalars(
            self._scoped().where(LLMProviderConfig.name == name)
        ).one_or_none()

    def unset_default(self, *, except_id: uuid.UUID | None = None) -> None:
        for row in self.session.scalars(self._scoped().where(LLMProviderConfig.is_default)):
            if row.id != except_id:
                row.is_default = False
        self.session.flush()

    def enabled(self) -> Sequence[LLMProviderConfig]:
        return self.session.scalars(
            self._scoped().where(LLMProviderConfig.enabled).order_by(*self._ordering())
        ).all()
