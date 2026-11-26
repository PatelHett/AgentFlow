"""Server-Sent Events for one execution (ADR-016).

The stream is a tail of the append-only ``execution_events`` table: every status change and log
record the worker writes becomes one SSE frame, in ``seq`` order, with ``id: <seq>`` so a client
can resume (``Last-Event-ID``). The stream ends with an ``end`` frame once the execution is
terminal and nothing is left to send, or after ``max_seconds`` (the client then reconnects).

Authorization happens once, when the stream opens (see ``open_stream_scope``); this module only
reads, always through an organization-scoped repository, and redacts every frame.
"""

import contextlib
import datetime as dt
import json
import time
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import AbstractContextManager

from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from agentflow_execution import TERMINAL_STATUSES, ExecutionStatus
from app.repositories.errors import NotAMemberError
from app.repositories.identity import IdentityRepository
from app.repositories.scoped import (
    ExecutionEventRepository,
    OrgScope,
    WorkflowExecutionRepository,
)
from app.schemas.executions import EventResponse, StreamToken
from app.services.authorization import Permission, require
from app.services.errors import AuthenticationError, NotFoundError
from app.services.executions import event_response
from app.services.stream_tokens import StreamClaims, StreamTokenSigner

SessionFactory = Callable[[], AbstractContextManager[Session]]
Sleep = Callable[[float], Awaitable[None]]
BATCH = 200
KEEPALIVE_SECONDS = 15.0


def issue_stream_token(
    session: Session,
    scope: OrgScope,
    signer: StreamTokenSigner,
    execution_id: uuid.UUID,
    now: dt.datetime,
    ttl: dt.timedelta,
) -> StreamToken:
    require(scope, Permission.EXECUTION_READ)
    if WorkflowExecutionRepository(session, scope).get(execution_id) is None:
        raise NotFoundError("execution")
    expires_at = now + ttl
    token = signer.issue(
        user_id=scope.user_id,
        organization_id=scope.organization_id,
        execution_id=execution_id,
        expires_at=expires_at,
    )
    return StreamToken(token=token, expires_at=expires_at)


def open_stream_scope(
    session: Session, user_id: uuid.UUID, organization_id: uuid.UUID, execution_id: uuid.UUID
) -> OrgScope:
    """Re-check membership and role at connect time and that the execution is visible."""
    try:
        scope = IdentityRepository(session).open_scope(user_id, organization_id)
    except NotAMemberError as exc:
        raise NotFoundError("organization") from exc
    require(scope, Permission.EXECUTION_READ)
    if WorkflowExecutionRepository(session, scope).get(execution_id) is None:
        raise NotFoundError("execution")
    return scope


def check_claims(claims: StreamClaims, organization_id: uuid.UUID, execution_id: uuid.UUID) -> None:
    """A stream token opens exactly the one stream it was issued for."""
    if claims.organization_id != organization_id or claims.execution_id != execution_id:
        raise AuthenticationError("stream token is for a different stream")


def frame(event: EventResponse) -> str:
    payload = event.model_dump_json()
    return f"id: {event.seq}\nevent: {event.kind}\ndata: {payload}\n\n"


async def stream_events(
    open_session: SessionFactory,
    scope: OrgScope,
    execution_id: uuid.UUID,
    *,
    after_seq: int,
    sleep: Sleep,
    interval: float,
    max_seconds: float,
    on_close: Callable[[], None] | None = None,
) -> AsyncIterator[str]:
    def poll(cursor: int) -> tuple[str | None, list[EventResponse]]:
        with open_session() as session:
            # Status first, events second: an execution seen as terminal has all its events
            # committed already (the worker writes both in one transaction).
            status = WorkflowExecutionRepository(session, scope).status_of(execution_id)
            rows = ExecutionEventRepository(session, scope).after(execution_id, cursor, limit=BATCH)
            return status, [event_response(r) for r in rows[:BATCH]]

    try:
        async for chunk in _tail(poll, after_seq, sleep, interval, max_seconds):
            yield chunk
    finally:
        if on_close is not None:
            on_close()  # frees the concurrency slot, also when the client disconnects


async def _tail(
    poll: Callable[[int], tuple[str | None, list[EventResponse]]],
    after_seq: int,
    sleep: Sleep,
    interval: float,
    max_seconds: float,
) -> AsyncIterator[str]:
    cursor = after_seq
    started = time.monotonic()
    idle = 0.0
    while True:
        status, events = await run_in_threadpool(poll, cursor)
        for event in events:
            cursor = event.seq
            yield frame(event)
        if events:
            idle = 0.0
            continue
        terminal = status is not None and ExecutionStatus(status) in TERMINAL_STATUSES
        if status is None or terminal:
            end = json.dumps({"status": status})
            yield f"event: end\ndata: {end}\n\n"
            return
        if time.monotonic() - started >= max_seconds:
            yield f"event: end\ndata: {json.dumps({'status': status, 'reconnect': True})}\n\n"
            return
        idle += interval
        if idle >= KEEPALIVE_SECONDS:
            idle = 0.0
            yield ": keepalive\n\n"
        await sleep(interval)


def parse_last_event_id(value: str | None) -> int:
    with contextlib.suppress(TypeError, ValueError):
        return max(int(value or 0), 0)
    return 0
