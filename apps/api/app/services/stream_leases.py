"""Concurrency slots and single-use stream tokens for SSE (ADR-016).

Every open stream holds one row in ``execution_stream_connections``. The row is the slot counted
against the per-user and per-organization caps (until it is closed, or expires: a backstop for a
process that died without closing) and, for a stream-token stream, the record that the token's
``jti`` was used. All decisions for one organization are serialized by a transaction advisory
lock, so two requests cannot both take the last slot or both use the same token.
"""

import datetime as dt
import uuid

from sqlalchemy import delete, func, select, text, update
from sqlalchemy.orm import Session

from app.models import ExecutionStreamConnection as Connection
from app.services.errors import AuthenticationError, StreamLimitError

# Rows are only needed while a token could still be replayed or a stream could still be open.
RETENTION = dt.timedelta(hours=1)


def acquire_stream_slot(
    session: Session,
    *,
    organization_id: uuid.UUID,
    user_id: uuid.UUID,
    execution_id: uuid.UUID,
    now: dt.datetime,
    expires_at: dt.datetime,
    jti: str | None,
    max_per_user: int,
    max_per_org: int,
) -> uuid.UUID:
    """Take a slot (and burn ``jti``) or raise; commits so the slot is visible to other requests.

    A refusal because of the caps does not burn the token: the client may retry with it.
    """
    session.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
        {"key": f"stream:{organization_id}"},
    )
    session.execute(delete(Connection).where(Connection.expires_at < now - RETENTION))
    if jti is not None and session.scalar(select(Connection.id).where(Connection.jti == jti)):
        raise AuthenticationError("stream token already used")
    in_org = Connection.organization_id == organization_id
    active = in_org & Connection.closed_at.is_(None) & (Connection.expires_at > now)
    org_count = session.scalar(select(func.count()).select_from(Connection).where(active)) or 0
    user_count = (
        session.scalar(
            select(func.count())
            .select_from(Connection)
            .where(active, Connection.user_id == user_id)
        )
        or 0
    )
    if user_count >= max_per_user or org_count >= max_per_org:
        raise StreamLimitError("user" if user_count >= max_per_user else "organization")
    connection = Connection(
        organization_id=organization_id,
        user_id=user_id,
        execution_id=execution_id,
        jti=jti,
        expires_at=expires_at,
    )
    session.add(connection)
    session.flush()
    connection_id = connection.id
    session.commit()
    return connection_id


def release_stream_slot(session: Session, connection_id: uuid.UUID, now: dt.datetime) -> None:
    session.execute(
        update(Connection)
        .where(Connection.id == connection_id, Connection.closed_at.is_(None))
        .values(closed_at=now)
    )
    session.commit()
