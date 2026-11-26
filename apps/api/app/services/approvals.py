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
from app.repositories.org_members import MemberRepository
from app.repositories.scoped import (
    ApprovalRequestRepository,
    AuditLogRepository,
    ExecutionEventRepository,
    OrgScope,
    WorkflowExecutionRepository,
)
from app.schemas.approvals import ApprovalPage, ApprovalResponse
from app.services.auth import Clock
from app.services.authorization import Permission, require
from app.services.errors import ApprovalConflictError, NotFoundError, PermissionDeniedError
from app.services.pagination import decode_time_cursor, encode_time_cursor

logger = logging.getLogger(__name__)

LISTABLE = {s.value for s in ApprovalStatus}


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

    # --- reading -------------------------------------------------------------------------------

    def list(self, *, status: str | None, limit: int, cursor: str | None) -> ApprovalPage:
        """Newest first. Default: requests a person can still decide."""
        require(self._scope, Permission.APPROVAL_READ)
        wanted = status or ApprovalStatus.PENDING.value
        now = self._db_now()
        after = decode_time_cursor(cursor) if cursor else None
        rows = self._requests.page(
            limit=limit,
            status=None if wanted == "all" else wanted,
            # a pending request past its expiry can no longer be decided: it is not "pending"
            not_expired_at=now if wanted == ApprovalStatus.PENDING.value else None,
            after=after,
        )
        page = rows[:limit]
        return ApprovalPage(
            items=[self._response(r, now) for r in page],
            next_cursor=(
                encode_time_cursor(page[-1].created_at, page[-1].id)
                if len(rows) > limit and page
                else None
            ),
        )

    def get(self, request_id: uuid.UUID) -> ApprovalResponse:
        require(self._scope, Permission.APPROVAL_READ)
        return self._response(self._load(request_id), self._db_now())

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
        nobody else could (a one-person organization must not be locked out)."""
        if (
            row.requested_by_id == self._scope.user_id
            and self._members.count_approvers_other_than(self._scope.user_id) > 0
        ):
            raise PermissionDeniedError("a request cannot be approved by its requester")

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

    def _response(self, row: ApprovalRequest, now: dt.datetime) -> ApprovalResponse:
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
        )
