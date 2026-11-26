"""The Postgres ``MemoryStore`` (ADR-026), plus the expiry purge.

SQLAlchemy Core over the migrated schema, every statement scoped by organization, blocking calls
in a thread like the other worker adapters. A write takes a per-organization advisory lock for
its transaction, so the cap checks and the insert are atomic: concurrent writers cannot exceed a
cap, and a cancelled call leaves the whole entry or none.
"""

import asyncio
import datetime as dt
import json
import logging
import uuid
from functools import cached_property
from typing import Any

from sqlalchemy import Connection, Engine, MetaData, Table, text
from sqlalchemy.exc import OperationalError

from agentflow_execution.quota import PlanKey, plan_for
from agentflow_tools.memory import (
    ENTRIES_PER_NAMESPACE,
    NAMESPACES_PER_OWNER,
    SESSION_ENTRIES_PER_EXECUTION,
    MemoryListed,
    MemoryPage,
    MemoryQuotaExceeded,
    MemoryRecord,
    MemoryRef,
    MemorySettings,
    MemoryUnavailable,
    encode_cursor,
)

logger = logging.getLogger("agentflow.worker.memory")
DEFAULT_SWEEP_INTERVAL_SECONDS = 3600.0

_LIVE = "(expires_at IS NULL OR expires_at > clock_timestamp())"


def _owner(ref: MemoryRef) -> tuple[str, dict[str, Any]]:
    """The WHERE fragment (and parameters) that selects the entries of ``ref``'s owner."""
    if ref.scope == "session":
        return "scope = 'session' AND execution_id = :execution", {"execution": ref.execution_id}
    if ref.user_id is not None:
        return "scope = 'persistent' AND user_id = :user", {"user": ref.user_id}
    return "scope = 'persistent' AND user_id IS NULL", {}


class PostgresMemoryStore:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    @cached_property
    def _tables(self) -> Table:
        return Table("memory_entries", MetaData(), autoload_with=self._engine)

    # -- sync bodies ----------------------------------------------------------------------

    def _settings(self, org: uuid.UUID) -> MemorySettings:
        with self._engine.connect() as conn:
            row = conn.execute(
                text(
                    "SELECT memory_enabled, retention_days FROM organization_memory_settings "
                    "WHERE organization_id = :o"
                ),
                {"o": org},
            ).one_or_none()
        return MemorySettings() if row is None else MemorySettings(row[0], row[1])

    def _execution_user(self, org: uuid.UUID, execution: uuid.UUID) -> uuid.UUID | None:
        with self._engine.connect() as conn:
            value = conn.execute(
                text(
                    "SELECT created_by_id FROM workflow_executions "
                    "WHERE id = :e AND organization_id = :o"
                ),
                {"e": execution, "o": org},
            ).scalar_one_or_none()
        return None if value is None else uuid.UUID(str(value))

    @staticmethod
    def _count(conn: Connection, sql: str, params: dict[str, Any]) -> int:
        return int(
            conn.execute(
                text(f"SELECT count(*) FROM memory_entries WHERE {sql}"),  # noqa: S608
                params,
            ).scalar_one()
        )

    def _write(
        self,
        org: uuid.UUID,
        ref: MemoryRef,
        value: str,
        provenance: dict[str, Any],
        ttl_days: int | None,
    ) -> bool:
        owner_sql, owner_params = _owner(ref)
        base = {"o": org, **owner_params}
        where = f"organization_id = :o AND {owner_sql}"
        identity = {**base, "ns": ref.namespace, "k": ref.key}
        with self._engine.begin() as conn:
            conn.execute(
                text("SELECT pg_advisory_xact_lock(hashtextextended(:name, 0))"),
                {"name": f"memory:{org}"},
            )
            # an expired entry still holds its unique slot until the sweep: clear it first
            conn.execute(
                text(
                    f"DELETE FROM memory_entries WHERE {where} AND namespace = :ns AND key = :k "  # noqa: S608 (fragments are constants built here, values are bound)
                    "AND expires_at <= clock_timestamp()"
                ),
                identity,
            )
            existing = conn.execute(
                text(
                    f"SELECT id FROM memory_entries WHERE {where} AND namespace = :ns AND key = :k"  # noqa: S608 (fragments are constants built here, values are bound)
                ),
                identity,
            ).scalar_one_or_none()
            if existing is None:
                self._check_caps(conn, org, ref, where, base)
            expires = (
                None if ttl_days is None else dt.datetime.now(dt.UTC) + dt.timedelta(days=ttl_days)
            )
            if existing is not None:
                conn.execute(
                    text(
                        "UPDATE memory_entries SET value = :v, provenance = cast(:p AS jsonb), "
                        "expires_at = :x WHERE id = :id AND organization_id = :o"
                    ),
                    {
                        "v": value,
                        "p": _json(_stamp(provenance)),
                        "x": expires,
                        "id": existing,
                        "o": org,
                    },
                )
                return True
            conn.execute(
                text(
                    "INSERT INTO memory_entries (organization_id, scope, user_id, execution_id, "
                    "namespace, key, value, provenance, expires_at) VALUES (:o, :scope, :user, "
                    ":execution, :ns, :k, :v, cast(:p AS jsonb), :x)"
                ),
                {
                    "o": org,
                    "scope": ref.scope,
                    "user": ref.user_id,
                    "execution": ref.execution_id,
                    "ns": ref.namespace,
                    "k": ref.key,
                    "v": value,
                    "p": _json(_stamp(provenance)),
                    "x": expires,
                },
            )
            return False

    def _check_caps(
        self, conn: Connection, org: uuid.UUID, ref: MemoryRef, where: str, base: dict[str, Any]
    ) -> None:
        live = f"{where} AND {_LIVE}"
        in_namespace = self._count(
            conn, f"{live} AND namespace = :ns", {**base, "ns": ref.namespace}
        )
        if in_namespace >= ENTRIES_PER_NAMESPACE:
            raise MemoryQuotaExceeded(
                f"namespace is full: {in_namespace} of {ENTRIES_PER_NAMESPACE} entries"
            )
        if in_namespace == 0:
            namespaces = int(
                conn.execute(
                    text(f"SELECT count(DISTINCT namespace) FROM memory_entries WHERE {live}"),  # noqa: S608 (fragments are constants built here, values are bound)
                    base,
                ).scalar_one()
            )
            if namespaces >= NAMESPACES_PER_OWNER:
                raise MemoryQuotaExceeded(
                    f"too many namespaces: {namespaces} of {NAMESPACES_PER_OWNER}"
                )
        if ref.scope == "session":
            used = self._count(conn, live, base)
            if used >= SESSION_ENTRIES_PER_EXECUTION:
                raise MemoryQuotaExceeded(
                    f"session memory is full: {used} of {SESSION_ENTRIES_PER_EXECUTION} entries"
                )
            return
        plan_key = conn.execute(
            text("SELECT plan_key FROM organization_subscriptions WHERE organization_id = :o"),
            {"o": org},
        ).scalar_one_or_none()
        limit = plan_for(str(plan_key or PlanKey.FREE.value)).max_memory_entries
        total = self._count(
            conn, f"organization_id = :o AND scope = 'persistent' AND {_LIVE}", {"o": org}
        )
        if total >= limit:
            raise MemoryQuotaExceeded(
                f"the organization's memory is full: {total} of {limit} entries"
            )

    def _read(self, org: uuid.UUID, ref: MemoryRef) -> MemoryRecord | None:
        owner_sql, params = _owner(ref)
        with self._engine.connect() as conn:
            row = conn.execute(
                text(
                    "SELECT value, provenance FROM memory_entries WHERE organization_id = :o "  # noqa: S608 (fragments are constants built here, values are bound)
                    f"AND {owner_sql} AND namespace = :ns AND key = :k AND {_LIVE}"
                ),
                {"o": org, "ns": ref.namespace, "k": ref.key, **params},
            ).one_or_none()
        return None if row is None else MemoryRecord(row[0], dict(row[1]))

    def _list(
        self,
        org: uuid.UUID,
        ref: MemoryRef,
        namespace: str | None,
        limit: int,
        cursor: tuple[str, str] | None,
    ) -> MemoryPage:
        owner_sql, params = _owner(ref)
        sql = f"organization_id = :o AND {owner_sql} AND {_LIVE}"
        params = {"o": org, **params, "lim": limit + 1}
        if namespace is not None:
            sql += " AND namespace = :ns"
            params["ns"] = namespace
        if cursor is not None:
            sql += " AND (namespace, key) > (:cns, :ckey)"
            params.update(cns=cursor[0], ckey=cursor[1])
        with self._engine.connect() as conn:
            rows = conn.execute(
                text(
                    "SELECT namespace, key, octet_length(value) AS size, updated_at "  # noqa: S608 (fragments are constants built here, values are bound)
                    f"FROM memory_entries WHERE {sql} ORDER BY namespace, key LIMIT :lim"
                ),
                params,
            ).all()
        page = rows[:limit]
        entries = [MemoryListed(r[0], r[1], int(r[2]), r[3].isoformat()) for r in page]
        more = len(rows) > limit
        return MemoryPage(entries, encode_cursor(page[-1][0], page[-1][1]) if more else None)

    def _delete(self, org: uuid.UUID, ref: MemoryRef) -> bool:
        owner_sql, params = _owner(ref)
        with self._engine.begin() as conn:
            return (
                conn.execute(
                    text(
                        "DELETE FROM memory_entries WHERE organization_id = :o "  # noqa: S608 (fragments are constants built here, values are bound)
                        f"AND {owner_sql} AND namespace = :ns AND key = :k AND {_LIVE}"
                    ),
                    {"o": org, "ns": ref.namespace, "k": ref.key, **params},
                ).rowcount
                > 0
            )

    # -- the port -------------------------------------------------------------------------

    @staticmethod
    async def _run[T](fn: Any, *args: Any) -> T:  # noqa: ANN401
        try:
            result: T = await asyncio.to_thread(fn, *args)
        except OperationalError:
            raise MemoryUnavailable() from None
        return result

    async def settings(self, organization_id: uuid.UUID) -> MemorySettings:
        return await self._run(self._settings, organization_id)

    async def execution_user(
        self, organization_id: uuid.UUID, execution_id: uuid.UUID
    ) -> uuid.UUID | None:
        return await self._run(self._execution_user, organization_id, execution_id)

    async def write(
        self,
        organization_id: uuid.UUID,
        ref: MemoryRef,
        value: str,
        provenance: dict[str, Any],
        ttl_days: int | None,
    ) -> bool:
        return await self._run(self._write, organization_id, ref, value, provenance, ttl_days)

    async def read(self, organization_id: uuid.UUID, ref: MemoryRef) -> MemoryRecord | None:
        return await self._run(self._read, organization_id, ref)

    async def list(
        self,
        organization_id: uuid.UUID,
        ref: MemoryRef,
        namespace: str | None,
        limit: int,
        cursor: tuple[str, str] | None,
    ) -> MemoryPage:
        return await self._run(self._list, organization_id, ref, namespace, limit, cursor)

    async def delete(self, organization_id: uuid.UUID, ref: MemoryRef) -> bool:
        return await self._run(self._delete, organization_id, ref)

    # -- retention ------------------------------------------------------------------------

    def purge_expired(self) -> int:
        """Physically delete expired entries, and session entries of finished executions (a
        missed cleanup). Expired entries are already invisible to reads."""
        with self._engine.begin() as conn:
            expired = conn.execute(
                text("DELETE FROM memory_entries WHERE expires_at <= clock_timestamp()")
            ).rowcount
            orphaned = conn.execute(
                text(
                    "DELETE FROM memory_entries m USING workflow_executions we "
                    "WHERE m.scope = 'session' AND m.execution_id = we.id "
                    "AND m.organization_id = we.organization_id "
                    "AND we.status IN ('COMPLETED', 'FAILED', 'CANCELLED')"
                )
            ).rowcount
        return int(expired + orphaned)


def _stamp(provenance: dict[str, Any]) -> dict[str, Any]:
    return {**provenance, "written_at": dt.datetime.now(dt.UTC).isoformat()}


def _json(value: dict[str, Any]) -> str:
    return json.dumps(value)


async def sweep_forever(
    store: PostgresMemoryStore, interval_seconds: float = DEFAULT_SWEEP_INTERVAL_SECONDS
) -> None:
    """The periodic expiry sweep (ADR-026): runs until cancelled; a failed pass is logged and the
    next one tries again. Expired entries are already invisible, so a late pass is harmless."""
    while True:
        try:
            removed = await asyncio.to_thread(store.purge_expired)
            if removed:
                logger.info("memory sweep removed %d entries", removed)
        except Exception:
            logger.warning("memory sweep failed", exc_info=True)
        await asyncio.sleep(interval_seconds)
