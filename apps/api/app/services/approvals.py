"""Human approval requests (ADR-014): list, read and decide.

The worker creates requests and pauses the Execution; this service only lets a person decide.
The decision is taken in one transaction under a row lock (the first decision wins; every other
one is a 409), recorded with the approver and the time, audited, and then the waiting workflow is
woken with a signal. The signal is only a wake-up: the workflow reads the decision back from the
database, so a lost signal delays a resume but never changes an outcome.
"""

import datetime as dt
import logging
import uuid
from typing import Any, Protocol

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from agentflow_execution import (
    ApprovalStatus,
    SignalMessage,
    approval_decided_signal,
    redact,
)
from app.models import ApprovalRequest
from app.models.enums import Role
from app.repositories.org_members import MemberRepository
from app.repositories.scoped import (
    ApprovalRequestRepository,
    ApprovalSettingRepository,
    AuditLogRepository,
    ExecutionEventRepository,
    ExecutionOrigin,
    OrgScope,
    WorkflowExecutionRepository,
    execution_origins,
)
from app.schemas.approvals import (
    ApprovalPage,
    ApprovalResponse,
    ApprovalSettingsResponse,
    ApprovalSettingsUpdate,
)
from app.services.auth import Clock
from app.services.authorization import Permission, require
from app.services.errors import ApprovalConflictError, NotFoundError, SeparationOfDutiesError
from app.services.pagination import decode_time_cursor, encode_time_cursor

logger = logging.getLogger(__name__)

LISTABLE = {s.value for s in ApprovalStatus}
DECIDED = (
    ApprovalStatus.APPROVED.value,
    ApprovalStatus.REJECTED.value,
    ApprovalStatus.EXPIRED.value,
)


class ApprovalSignaler(Protocol):
    """Wakes the workflow that waits for a request. Only ever a Temporal client."""

    def signal(self, workflow_id: str, message: SignalMessage) -> None: ...


class ApprovalService:
    def __init__(
        self, session: Session, scope: OrgScope, clock: Clock, signaler: ApprovalSignaler
    ) -> None:
        self._db = session
        self._scope = scope
        self._clock = clock
        self._signaler = signaler
        self._requests = ApprovalRequestRepository(session, scope)
        self._executions = WorkflowExecutionRepository(session, scope)
        self._events = ExecutionEventRepository(session, scope)
        self._members = MemberRepository(session, scope)
        self._audit = AuditLogRepository(session, scope)
        self._settings = ApprovalSettingRepository(session, scope)

    # --- reading -------------------------------------------------------------------------------

    def list(self, *, status: str | None, limit: int, cursor: str | None) -> ApprovalPage:
        """Newest first. Default: requests a person can still decide. ``decided`` is every request
        that can no longer be decided (approved, rejected or expired); ``expired`` includes a
        pending request past its expiry that the worker has not settled yet."""
        require(self._scope, Permission.APPROVAL_READ)
        wanted = status or ApprovalStatus.PENDING.value
        now = self._db_now()
        after = decode_time_cursor(cursor) if cursor else None
        statuses: tuple[str, ...] | None = None
        if wanted == "decided":
            statuses = DECIDED
        elif wanted == ApprovalStatus.EXPIRED.value:
            statuses = (ApprovalStatus.EXPIRED.value,)
        rows = self._requests.page(
            limit=limit,
            status=None if wanted in ("all", "decided", ApprovalStatus.EXPIRED.value) else wanted,
            # a pending request past its expiry can no longer be decided: it is not "pending"
            not_expired_at=now if wanted == ApprovalStatus.PENDING.value else None,
            after=after,
            statuses=statuses,
            lapsed_pending_at=now if statuses is not None else None,
        )
        page = rows[:limit]
        origins = execution_origins(self._db, self._scope, (r.execution_id for r in page))
        return ApprovalPage(
            items=[self._response(r, now, origins.get(r.execution_id)) for r in page],
            next_cursor=(
                encode_time_cursor(page[-1].created_at, page[-1].id)
                if len(rows) > limit and page
                else None
            ),
        )

    def get(self, request_id: uuid.UUID) -> ApprovalResponse:
        require(self._scope, Permission.APPROVAL_READ)
        row = self._load(request_id)
        origins = execution_origins(self._db, self._scope, [row.execution_id])
        return self._response(row, self._db_now(), origins.get(row.execution_id))

    # --- the organization's setting ------------------------------------------------------------

    def settings(self) -> ApprovalSettingsResponse:
        """Every member may read how approvals work here."""
        require(self._scope, Permission.ORG_READ)
        row = self._settings.get()
        return ApprovalSettingsResponse(
            owners_may_self_approve=row.owners_may_self_approve if row is not None else False
        )

    def update_settings(self, body: ApprovalSettingsUpdate) -> ApprovalSettingsResponse:
        """Owners and Admins only: the people who decide approvals."""
        require(self._scope, Permission.APPROVAL_DECIDE)
        row = self._settings.save(body.owners_may_self_approve)
        self._audit.record(
            "approval.settings_updated",
            "approval_settings",
            details={"owners_may_self_approve": row.owners_may_self_approve},
        )
        self._db.commit()
        return ApprovalSettingsResponse(owners_may_self_approve=row.owners_may_self_approve)

    # --- deciding ------------------------------------------------------------------------------

    def approve(self, request_id: uuid.UUID, comment: str | None) -> ApprovalResponse:
        return self._decide(request_id, ApprovalStatus.APPROVED, comment)

    def reject(self, request_id: uuid.UUID, comment: str | None) -> ApprovalResponse:
        return self._decide(request_id, ApprovalStatus.REJECTED, comment)

    def _decide(
        self, request_id: uuid.UUID, decision: ApprovalStatus, comment: str | None
    ) -> ApprovalResponse:
        require(self._scope, Permission.APPROVAL_DECIDE)
        row = self._requests.get_for_update(request_id)  # org-scoped: another org's id is a 404
        if row is None:
            raise NotFoundError("approval request")
        if row.status != ApprovalStatus.PENDING.value:
            raise ApprovalConflictError("approval_already_decided")
        now = self._db_now()
        if row.expires_at <= now:
            raise ApprovalConflictError("approval_expired")
        self._refuse_own_request(row)
        self_approved = (
            row.requested_by_id is not None and row.requested_by_id == self._scope.user_id
        )
        row.status = decision.value
        row.decided_by_id = self._scope.user_id
        row.decided_at = now
        row.decision_comment = comment
        execution = self._executions.get(row.execution_id)
        workflow_id = execution.temporal_workflow_id if execution is not None else None
        self._audit.record(
            f"approval.{decision.value}",
            "approval_request",
            resource_id=row.id,
            details={
                "execution_id": str(row.execution_id),
                "node_id": row.node_id,
                "kind": (row.requested_action or {}).get("kind"),
                "tool": row.tool_name,
                "decided_at": now.isoformat(),
                "has_comment": comment is not None,
                "self_approved": self_approved,
            },
        )
        self._events.add(
            execution_id=row.execution_id,
            node_id=row.node_id,
            kind="approval.decided",
            level="info" if decision is ApprovalStatus.APPROVED else "warning",
            message=f"approval {decision.value} at {row.node_id}",
            data={
                "approval_request_id": str(row.id),
                "decision": decision.value,
                "decided_by_id": str(self._scope.user_id),
            },
            trace_id=execution.trace_id if execution is not None else None,
        )
        self._db.commit()  # the decision is durable before anyone is woken
        if workflow_id is not None:
            self._wake(workflow_id, row.id, decision)
        self._db.refresh(row)
        return self._response(row, self._db_now())

    def _refuse_own_request(self, row: ApprovalRequest) -> None:
        """Separation of duties: the person who started the Execution does not approve it, unless
        nobody else could (a one-person organization must not be locked out), or the organization
        lets Owners and Admins approve their own runs (``owners_may_self_approve``)."""
        if row.requested_by_id != self._scope.user_id:
            return
        if self._self_approval_allowed():
            return
        if self._members.count_approvers_other_than(self._scope.user_id) > 0:
            raise SeparationOfDutiesError("a request cannot be approved by its requester")

    def _self_approval_allowed(self) -> bool:
        if self._scope.role not in (Role.OWNER, Role.ADMIN):
            return False
        setting = self._settings.get()
        return setting is not None and setting.owners_may_self_approve

    def _wake(self, workflow_id: str, request_id: uuid.UUID, decision: ApprovalStatus) -> None:
        try:
            self._signaler.signal(workflow_id, approval_decided_signal(request_id, decision))
        except Exception:
            # The decision is saved; the workflow re-reads it at its next check at the latest.
            logger.warning("could not signal workflow %s for approval %s", workflow_id, request_id)

    # --- helpers -------------------------------------------------------------------------------

    def _load(self, request_id: uuid.UUID) -> ApprovalRequest:
        row = self._requests.get(request_id)
        if row is None:
            raise NotFoundError("approval request")
        return row

    def _db_now(self) -> dt.datetime:
        """The database clock. The worker settles expiry with ``clock_timestamp()``; deciding with
        the application clock too would answer differently at the boundary when the clocks skew."""
        now: dt.datetime = self._db.execute(select(func.clock_timestamp())).scalar_one()
        return now

    def _response(
        self, row: ApprovalRequest, now: dt.datetime, origin: ExecutionOrigin | None = None
    ) -> ApprovalResponse:
        # the approver must see the complete arguments the grant binds: bodies are NOT dropped here
        # (secrets were already redacted when the request was stored)
        action: dict[str, Any] = redact(row.requested_action or {})
        status = ApprovalStatus(row.status)
        if status is ApprovalStatus.PENDING and row.expires_at <= now:
            status = ApprovalStatus.EXPIRED
        return ApprovalResponse(
            id=row.id,
            execution_id=row.execution_id,
            node_id=row.node_id,
            status=status.value,
            kind=str(action.get("kind") or "gate"),
            tool=row.tool_name,
            requested_action=action,
            context=redact(row.context, email_bodies=True) if row.context is not None else None,
            untrusted_fields=[
                "requested_action.prompt",
                "requested_action.arguments",
                "context",
                "decision_comment",
            ],
            expires_at=row.expires_at,
            created_at=row.created_at,
            requested_by_id=row.requested_by_id,
            decided_by_id=row.decided_by_id,
            decided_at=row.decided_at,
            decision_comment=(
                None if row.decision_comment is None else str(redact(row.decision_comment))
            ),
            used=row.consumed_at is not None,
            workflow_id=origin.workflow_id if origin is not None else None,
            workflow_name=origin.workflow_name if origin is not None else None,
            node_label=_node_label(origin.definition, row.node_id) if origin is not None else None,
        )


def _node_label(definition: dict[str, Any] | None, node_id: str) -> str | None:
    """The node's label in the version's graph, or None. The graph is read defensively: it is a
    stored snapshot, not re-validated here."""
    nodes = (definition or {}).get("nodes")
    if not isinstance(nodes, list):
        return None
    for node in nodes:
        if isinstance(node, dict) and node.get("id") == node_id:
            metadata = node.get("metadata")
            label = metadata.get("label") if isinstance(metadata, dict) else None
            return label if isinstance(label, str) and label else None
    return None
