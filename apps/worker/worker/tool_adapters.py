"""Postgres adapters for the tool registry's ports (ADR-012).

Like ``PostgresExecutionStore`` they use SQLAlchemy Core on tables reflected lazily from the
Alembic-migrated schema, scope every statement by organization, and never import the API.
Blocking calls run in a thread so the activity event loop stays responsive.
"""

import asyncio
import datetime as dt
import uuid
from collections.abc import Callable, Mapping
from functools import cached_property
from typing import Any

import httpx
from sqlalchemy import Connection, Engine, MetaData, Table, delete, func, select, text, update
from sqlalchemy.dialects.postgresql import insert

from agentflow_integrations import (
    ConnectorError,
    CredentialCipher,
    CredentialError,
    ErrorCode,
    GmailConnector,
    GoogleClientConfig,
    SealedCredentials,
)
from agentflow_integrations.connector import Connector
from agentflow_tools import (
    ApprovalGrant,
    AuditEntry,
    ConnectionUnavailableError,
    ResolvedConnection,
    StoredResult,
)
from agentflow_tools.spec import PROVIDERS_BY_KIND
from worker.acting_user import acting_user, is_member


class _Tables:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def reflect(self, name: str) -> Table:
        return Table(name, MetaData(), autoload_with=self._engine)


class PostgresToolPermissions(_Tables):
    """Organization-level grants: a tool without a row for the organization is denied."""

    @cached_property
    def _grants(self) -> Table:
        return self.reflect("organization_tool_grants")

    def _names(self, organization_id: uuid.UUID) -> frozenset[str]:
        g = self._grants.c
        with self._engine.connect() as conn:
            rows = conn.execute(select(g.tool_name).where(g.organization_id == organization_id))
            return frozenset(row.tool_name for row in rows)

    async def is_granted(self, organization_id: uuid.UUID, tool: str) -> bool:
        return tool in await self.granted_tools(organization_id)

    async def granted_tools(self, organization_id: uuid.UUID) -> frozenset[str]:
        return await asyncio.to_thread(self._names, organization_id)


class PostgresAuditSink(_Tables):
    """Appends one row per tool invocation attempt to the append-only ``audit_logs`` table."""

    @cached_property
    def _audit(self) -> Table:
        return self.reflect("audit_logs")

    def _insert(self, entry: AuditEntry) -> None:
        details: dict[str, Any] = {
            "tool": entry.tool,
            "outcome": entry.outcome,
            "execution_id": str(entry.execution_id) if entry.execution_id else None,
            "node_id": entry.node_id,
            "reason": entry.reason,
            "arguments": entry.arguments,
            "connection_id": entry.connection_id,
            "idempotency_key": entry.idempotency_key,
            "duration_ms": entry.duration_ms,
        }
        if entry.agent_version_id:
            details["agent_version_id"] = entry.agent_version_id
        if entry.details:  # tool-reported facts, e.g. web.search: provider, result_count, cache_hit
            details["tool_details"] = entry.details
        with self._engine.begin() as conn:
            conn.execute(
                insert(self._audit).values(
                    organization_id=entry.organization_id,
                    actor_user_id=entry.actor_user_id,
                    actor_type=entry.actor,
                    action=f"tool.{entry.outcome}",
                    resource_type="tool",
                    resource_id=None,
                    details=details,
                )
            )

    async def record(self, entry: AuditEntry) -> None:
        await asyncio.to_thread(self._insert, entry)


# One atomic statement: either this call consumes the grant, or nothing changes. The grant is the
# id of an approval request; it must be approved, unexpired, unused and bound to exactly this
# organization, execution, tool and arguments digest (ADR-014).
_CONSUME_GRANT = text(
    "UPDATE approval_requests SET consumed_at = clock_timestamp() "
    "WHERE id = :id AND organization_id = :org AND execution_id = :execution "
    "AND tool_name = :tool AND arguments_digest = :digest "
    "AND status = 'approved' AND consumed_at IS NULL AND expires_at > clock_timestamp() "
    "RETURNING id"
)


class PostgresApprovalVerifier:
    """The real ``ApprovalVerifier``: backed by ``approval_requests``, single use."""

    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def _consume(
        self,
        organization_id: uuid.UUID,
        grant: ApprovalGrant,
        tool: str,
        arguments_digest: str,
        execution_id: uuid.UUID | None,
    ) -> bool:
        try:
            request_id = uuid.UUID(grant.token)
        except ValueError:
            return False
        if execution_id is None:
            return False  # a grant is bound to an execution; a call outside one has none
        with self._engine.begin() as conn:
            row = conn.execute(
                _CONSUME_GRANT,
                {
                    "id": request_id,
                    "org": organization_id,
                    "execution": execution_id,
                    "tool": tool,
                    "digest": arguments_digest,
                },
            ).one_or_none()
        return row is not None

    async def verify(
        self,
        organization_id: uuid.UUID,
        grant: ApprovalGrant,
        tool: str,
        arguments_digest: str,
        execution_id: uuid.UUID | None,
    ) -> bool:
        return await asyncio.to_thread(
            self._consume, organization_id, grant, tool, arguments_digest, execution_id
        )


IDEMPOTENCY_TTL = dt.timedelta(days=7)  # far beyond any retry window of one execution
_PURGE_BATCH = 100


class PostgresIdempotencyStore(_Tables):
    """Stored results of idempotent calls. A record expires after ``ttl`` (the database clock): it
    is no longer replayed and is purged, so results do not accumulate forever."""

    def __init__(self, engine: Engine, *, ttl: dt.timedelta = IDEMPOTENCY_TTL) -> None:
        super().__init__(engine)
        self._ttl_seconds = ttl.total_seconds()

    @cached_property
    def _records(self) -> Table:
        return self.reflect("tool_idempotency_records")

    def _expired(self) -> Any:  # noqa: ANN401
        return self._records.c.created_at <= func.clock_timestamp() - func.make_interval(
            0, 0, 0, 0, 0, 0, self._ttl_seconds
        )

    def _get(self, organization_id: uuid.UUID, tool: str, key: str) -> StoredResult | None:
        r = self._records.c
        with self._engine.connect() as conn:
            row = conn.execute(
                select(r.request_hash, r.result).where(
                    r.organization_id == organization_id,
                    r.tool_name == tool,
                    r.idempotency_key == key,
                    ~self._expired(),
                )
            ).one_or_none()
        return None if row is None else StoredResult(row.request_hash, row.result)

    def _put(self, organization_id: uuid.UUID, tool: str, key: str, stored: StoredResult) -> None:
        r = self._records.c
        statement = (
            insert(self._records)
            .values(
                organization_id=organization_id,
                tool_name=tool,
                idempotency_key=key,
                request_hash=stored.request_hash,
                result=stored.result,
            )
            .on_conflict_do_nothing(
                index_elements=["organization_id", "tool_name", "idempotency_key"]
            )
        )
        with self._engine.begin() as conn:
            # an expired record under this very key must not block the new one
            conn.execute(
                delete(self._records).where(
                    r.organization_id == organization_id,
                    r.tool_name == tool,
                    r.idempotency_key == key,
                    self._expired(),
                )
            )
            conn.execute(statement)
            self._purge(conn, _PURGE_BATCH)  # amortized: every write retires a few old records

    def _purge(self, conn: Connection, limit: int) -> int:
        r = self._records.c
        doomed = select(r.id).where(self._expired()).limit(limit)
        return conn.execute(delete(self._records).where(r.id.in_(doomed))).rowcount

    def _purge_all(self) -> int:
        total = 0
        with self._engine.begin() as conn:
            while (removed := self._purge(conn, 1000)) > 0:
                total += removed
        return total

    async def get(self, organization_id: uuid.UUID, tool: str, key: str) -> StoredResult | None:
        return await asyncio.to_thread(self._get, organization_id, tool, key)

    async def put(
        self, organization_id: uuid.UUID, tool: str, key: str, stored: StoredResult
    ) -> None:
        await asyncio.to_thread(self._put, organization_id, tool, key, stored)

    async def purge_expired(self) -> int:
        """Delete every expired record; returns how many."""
        return await asyncio.to_thread(self._purge_all)


# Mirrors ``app.services.google_app.CALLBACK_PATH`` (the worker never imports the API): the redirect
# URI is only needed to build a connector; a token refresh does not send it.
_GOOGLE_CALLBACK_PATH = "/api/integrations/gmail/callback"


class PostgresConnectionResolver(_Tables):
    """Resolves an integration connection of ONE organization for ONE person (ADR-033).

    A connection is personal: it resolves only when its owner (``connected_by_id``) is the
    execution's acting user (manual run: who started it; schedule or webhook: its creator, see
    ``worker.acting_user``) and still a member of the organization. Everything else, another
    person's connection included, is simply "not available". The organization filter is part of
    the query, so a connection id of another organization is not found either. It decrypts in
    memory and refreshes tokens that are about to expire, with the organization's own Google app
    when one is saved and the server's environment connector otherwise."""

    def __init__(
        self,
        engine: Engine,
        cipher: CredentialCipher | None,
        connectors: Mapping[str, Connector],
        *,
        clock: Callable[[], dt.datetime] = lambda: dt.datetime.now(dt.UTC),
        http: httpx.Client | None = None,
    ) -> None:
        super().__init__(engine)
        self._cipher = cipher
        self._connectors = connectors
        self._clock = clock
        self._http = http

    @cached_property
    def _connections(self) -> Table:
        return self.reflect("integration_connections")

    def _connector(
        self, conn: Connection, organization_id: uuid.UUID, provider: str
    ) -> Connector | None:
        """The organization's own Google app first (its secret decrypted in memory only)."""
        if provider == "gmail" and self._cipher is not None and self._http is not None:
            row = conn.execute(
                text(
                    "SELECT client_id, encrypted_client_secret, encryption_key_id, public_base_url "
                    "FROM organization_google_apps WHERE organization_id = :o"
                ),
                {"o": organization_id},
            ).one_or_none()
            if row is not None:
                try:
                    secret = self._cipher.decrypt_text(
                        SealedCredentials(bytes(row.encrypted_client_secret), row.encryption_key_id)
                    )
                except CredentialError:
                    return self._connectors.get(provider)
                return GmailConnector(
                    GoogleClientConfig(
                        client_id=row.client_id,
                        client_secret=secret,
                        redirect_uri=f"{row.public_base_url}{_GOOGLE_CALLBACK_PATH}",
                    ),
                    self._http,
                )
        return self._connectors.get(provider)

    def _resolve(
        self,
        organization_id: uuid.UUID,
        connection_id: str,
        kind: str,
        execution_id: uuid.UUID | None,
        acting_user_id: uuid.UUID | None,
    ) -> ResolvedConnection:
        unavailable = ConnectionUnavailableError("connection is not available to this organization")
        try:
            row_id = uuid.UUID(connection_id)
        except ValueError:
            raise unavailable from None
        c = self._connections.c
        with self._engine.connect() as conn:
            # With an execution the acting user comes from trusted rows; the caller's claim is
            # only for a caller that has no execution (never trusted next to an execution id).
            acting = (
                acting_user(conn, organization_id, execution_id)
                if execution_id is not None
                else acting_user_id
            )
            row = conn.execute(
                select(
                    c.provider,
                    c.status,
                    c.connected_by_id,
                    c.encrypted_credentials,
                    c.encryption_key_id,
                ).where(c.id == row_id, c.organization_id == organization_id)
            ).one_or_none()
            if (
                row is None
                or acting is None
                or row.connected_by_id != acting
                or row.status != "active"
                or row.provider not in PROVIDERS_BY_KIND.get(kind, ())
                or not is_member(conn, organization_id, acting)
            ):
                raise unavailable
            connector = self._connector(conn, organization_id, row.provider)
        if connector is None or self._cipher is None:
            raise ConnectionUnavailableError("this worker is not configured for the connection")
        try:
            tokens = self._cipher.unseal(
                SealedCredentials(bytes(row.encrypted_credentials), row.encryption_key_id)
            )
        except CredentialError:
            raise ConnectionUnavailableError("the connection credentials cannot be used") from None
        now = self._clock()
        if tokens.is_expired(now):
            try:
                tokens = connector.refresh(tokens, now)
            except ConnectorError as exc:
                if exc.code is ErrorCode.AUTH_EXPIRED:
                    self._set_expired(organization_id, row_id)
                    raise ConnectionUnavailableError("the connection has expired") from None
                raise
            sealed = self._cipher.seal(tokens)  # always the active key
            with self._engine.begin() as conn:
                conn.execute(
                    update(self._connections)
                    .where(c.id == row_id, c.organization_id == organization_id)
                    .values(
                        encrypted_credentials=sealed.ciphertext, encryption_key_id=sealed.key_id
                    )
                )
        return ResolvedConnection(str(row_id), row.provider, connector, tokens)

    def _set_expired(self, organization_id: uuid.UUID, row_id: uuid.UUID) -> None:
        c = self._connections.c
        with self._engine.begin() as conn:
            conn.execute(
                update(self._connections)
                .where(c.id == row_id, c.organization_id == organization_id)
                .values(status="expired", details={"last_error": ErrorCode.AUTH_EXPIRED.value})
            )

    async def resolve(
        self,
        organization_id: uuid.UUID,
        connection_id: str,
        kind: str,
        *,
        execution_id: uuid.UUID | None = None,
        acting_user_id: uuid.UUID | None = None,
    ) -> ResolvedConnection:
        return await asyncio.to_thread(
            self._resolve, organization_id, connection_id, kind, execution_id, acting_user_id
        )
