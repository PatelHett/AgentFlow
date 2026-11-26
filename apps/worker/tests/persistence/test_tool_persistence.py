"""Seams 2 and 4 against the real migrated Postgres: grants, audit log, idempotency, connections.

The tool registry runs with the worker's Postgres adapters; rows are read back with plain SQL.
"""

import datetime as dt
import uuid

import httpx
import pytest
from cryptography.fernet import Fernet
from pg_fixtures import engine, store, throwaway_database  # noqa: F401
from sqlalchemy import Engine, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from agentflow_integrations import CredentialCipher, MockMailConnector, TokenSet
from agentflow_llm import MockProvider
from agentflow_tools import (
    BuiltinDependencies,
    ConnectionUnavailableError,
    ToolRegistry,
    ToolRunner,
    default_tool_registry,
)
from agentflow_tools.http_tool import HttpPolicy, http_request_tool
from agentflow_tools.ports import StoredResult, ToolIdentity, ToolRequest
from worker.config import WorkerSettings
from worker.tool_adapters import (
    PostgresAuditSink,
    PostgresConnectionResolver,
    PostgresIdempotencyStore,
    PostgresToolPermissions,
)
from worker.tool_wiring import build_tool_runner

pytestmark = pytest.mark.anyio

NOW = dt.datetime(2030, 6, 1, tzinfo=dt.UTC)


class World:
    def __init__(self, engine: Engine) -> None:
        self.engine = engine
        self.cipher = CredentialCipher({"k1": Fernet.generate_key()})
        with Session(engine) as session:
            tag = uuid.uuid4().hex[:12]

            def org(name: str) -> uuid.UUID:
                return uuid.UUID(
                    str(
                        session.execute(
                            text(
                                "insert into organizations (name, slug) "
                                "values (:s, :s) returning id"
                            ),
                            {"s": f"{name}-{tag}"},
                        ).scalar_one()
                    )
                )

            self.org_a, self.org_b = org("a"), org("b")
            self.user = session.execute(
                text("insert into users (email, display_name) values (:e, 'U') returning id"),
                {"e": f"u-{tag}@example.com"},
            ).scalar_one()
            session.commit()

    def grant(self, org: uuid.UUID, tool: str) -> None:
        with self.engine.begin() as conn:
            conn.execute(
                text(
                    "insert into organization_tool_grants "
                    "(organization_id, tool_name, granted_by_id) "
                    "values (:o, :t, :u)"
                ),
                {"o": org, "t": tool, "u": self.user},
            )

    def connection(
        self,
        org: uuid.UUID,
        *,
        provider: str = "mock",
        status: str = "active",
        expires: dt.datetime = dt.datetime(2099, 1, 1, tzinfo=dt.UTC),
    ) -> uuid.UUID:
        sealed = self.cipher.seal(TokenSet("access-1", "refresh-1", expires))
        with self.engine.begin() as conn:
            return uuid.UUID(
                str(
                    conn.execute(
                        text(
                            "insert into integration_connections "
                            "(organization_id, connected_by_id, provider, "
                            "external_account_id, status, encrypted_credentials, "
                            "encryption_key_id) "
                            "values (:o, :u, :p, :a, :s, :c, :k) returning id"
                        ),
                        {
                            "o": org,
                            "u": self.user,
                            "p": provider,
                            "a": uuid.uuid4().hex,
                            "s": status,
                            "c": sealed.ciphertext,
                            "k": sealed.key_id,
                        },
                    ).scalar_one()
                )
            )

    def runner(self, mail: MockMailConnector | None = None) -> ToolRunner:
        mail = mail or MockMailConnector(newest_first=True)
        return ToolRunner(
            default_tool_registry(BuiltinDependencies()),
            PostgresToolPermissions(self.engine),
            PostgresAuditSink(self.engine),
            idempotency=PostgresIdempotencyStore(self.engine),
            connections=PostgresConnectionResolver(
                self.engine, self.cipher, {"mock": mail}, clock=lambda: NOW
            ),
        )

    def audit_rows(self, org: uuid.UUID) -> list[dict[str, object]]:
        with self.engine.connect() as conn:
            rows = conn.execute(
                text(
                    "select action, actor_type, resource_type, details from audit_logs "
                    "where organization_id = :o order by created_at, id"
                ),
                {"o": org},
            ).all()
        return [dict(r._mapping) for r in rows]


@pytest.fixture
def world(engine: Engine) -> World:
    return World(engine)


def _request(
    org: uuid.UUID, tool: str, arguments: dict[str, object], **kwargs: object
) -> ToolRequest:
    identity = ToolIdentity(org, "system", uuid.uuid4(), "node-1")
    return ToolRequest(tool, arguments, identity, **kwargs)  # type: ignore[arg-type]


async def test_grants_come_from_the_organizations_rows_only(world: World) -> None:
    world.grant(world.org_a, "text.transform")
    permissions = PostgresToolPermissions(world.engine)

    assert await permissions.is_granted(world.org_a, "text.transform") is True
    assert await permissions.is_granted(world.org_b, "text.transform") is False
    assert await permissions.granted_tools(world.org_a) == frozenset({"text.transform"})


async def test_invocations_are_appended_to_the_audit_log_allowed_denied_and_failed(
    world: World,
) -> None:
    world.grant(world.org_a, "text.transform")
    runner = world.runner()
    ok = _request(world.org_a, "text.transform", {"text": " a ", "operation": "trim"})
    bad = _request(world.org_a, "text.transform", {"text": "a", "operation": "nope"})
    denied = _request(world.org_b, "text.transform", {"text": "a", "operation": "trim"})

    await runner.run(ok)
    for request in (bad, denied):
        with pytest.raises(Exception):  # noqa: B017, PT011
            await runner.run(request)

    rows_a, rows_b = world.audit_rows(world.org_a), world.audit_rows(world.org_b)
    assert [r["action"] for r in rows_a] == ["tool.succeeded", "tool.failed"]
    assert [r["action"] for r in rows_b] == ["tool.denied"]
    first = rows_a[0]
    assert first["actor_type"] == "system" and first["resource_type"] == "tool"
    details = first["details"]
    assert isinstance(details, dict)
    assert details["tool"] == "text.transform"
    assert details["execution_id"] == str(ok.identity.execution_id)
    assert details["node_id"] == "node-1"


async def test_the_audit_log_stays_append_only_for_tool_records(world: World) -> None:
    world.grant(world.org_a, "text.transform")
    await world.runner().run(
        _request(world.org_a, "text.transform", {"text": "a", "operation": "trim"})
    )

    with pytest.raises(DBAPIError), world.engine.begin() as conn:
        conn.execute(
            text("update audit_logs set action = 'tool.hacked' where organization_id = :o"),
            {"o": world.org_a},
        )
    with pytest.raises(DBAPIError), world.engine.begin() as conn:
        conn.execute(text("delete from audit_logs where organization_id = :o"), {"o": world.org_a})


async def test_credentials_never_reach_the_stored_audit_details(world: World) -> None:
    world.grant(world.org_a, "text.transform")
    await world.runner().run(
        _request(
            world.org_a,
            "text.transform",
            {"text": "Bearer abcdefgh12345678 and token=zzz999999", "operation": "trim"},
        )
    )

    stored = str(world.audit_rows(world.org_a))

    assert "abcdefgh12345678" not in stored
    assert "zzz999999" not in stored


async def test_idempotency_records_survive_and_are_scoped_to_the_organization(world: World) -> None:
    store = PostgresIdempotencyStore(world.engine)
    await store.put(world.org_a, "http.request", "k1", StoredResult("hash", {"status_code": 200}))
    await store.put(world.org_a, "http.request", "k1", StoredResult("other", {"status_code": 500}))

    assert await store.get(world.org_a, "http.request", "k1") == StoredResult(
        "hash", {"status_code": 200}
    )  # the first write wins
    assert await store.get(world.org_b, "http.request", "k1") is None
    assert await store.get(world.org_a, "http.request", "other-key") is None


async def test_idempotency_records_expire_and_can_be_purged(world: World) -> None:
    store = PostgresIdempotencyStore(world.engine, ttl=dt.timedelta(days=7))
    await store.put(world.org_a, "http.request", "old", StoredResult("h1", {"status_code": 200}))
    await store.put(world.org_a, "http.request", "new", StoredResult("h2", {"status_code": 200}))
    with world.engine.begin() as conn:
        conn.execute(
            text(
                "update tool_idempotency_records set created_at = now() - interval '8 days' "
                "where idempotency_key = 'old' and organization_id = :o"
            ),
            {"o": world.org_a},
        )

    assert await store.get(world.org_a, "http.request", "old") is None  # expired: not replayed
    assert await store.get(world.org_a, "http.request", "new") is not None
    # a new call with the expired key stores its own result instead of colliding with the old row
    await store.put(world.org_a, "http.request", "old", StoredResult("h3", {"status_code": 201}))
    assert await store.get(world.org_a, "http.request", "old") == StoredResult(
        "h3", {"status_code": 201}
    )

    with world.engine.begin() as conn:
        conn.execute(
            text(
                "update tool_idempotency_records set created_at = now() - interval '9 days' "
                "where organization_id = :o"
            ),
            {"o": world.org_a},
        )
    assert await store.purge_expired() == 2
    assert await store.get(world.org_a, "http.request", "new") is None


async def test_a_secret_in_a_response_is_not_stored_in_the_idempotency_record(
    world: World,
) -> None:
    world.grant(world.org_a, "http.request")
    registry = ToolRegistry()
    registry.register(
        http_request_tool(
            HttpPolicy(allowed_hosts=frozenset({"api.example.com"})),
            resolver=_public_resolver,
            transport=httpx.MockTransport(
                lambda r: httpx.Response(200, text='{"access_token": "tok-stored-777", "ok": 1}')
            ),
        )
    )
    registry.seal()
    runner = ToolRunner(
        registry,
        PostgresToolPermissions(world.engine),
        PostgresAuditSink(world.engine),
        idempotency=PostgresIdempotencyStore(world.engine),
    )

    await runner.run(
        _request(
            world.org_a,
            "http.request",
            {"method": "GET", "url": "https://api.example.com/", "headers": {"X-Auth": "hdr-888"}},
            idempotency_key="k-secret",
        )
    )

    with world.engine.connect() as conn:
        stored = str(
            conn.execute(
                text("select result from tool_idempotency_records where organization_id = :o"),
                {"o": world.org_a},
            ).all()
        )
    assert "tok-stored-777" not in stored
    assert "hdr-888" not in str(world.audit_rows(world.org_a))


async def _public_resolver(host: str, port: int) -> list[str]:
    return ["93.184.216.34"]


async def test_a_mail_connection_resolves_for_its_own_organization_only(world: World) -> None:
    mine = world.connection(world.org_a)
    resolver = PostgresConnectionResolver(
        world.engine, world.cipher, {"mock": MockMailConnector()}, clock=lambda: NOW
    )

    resolved = await resolver.resolve(world.org_a, str(mine), "mail")

    assert resolved.tokens.access_token == "access-1"
    with pytest.raises(ConnectionUnavailableError):
        await resolver.resolve(world.org_b, str(mine), "mail")  # someone else's connection
    with pytest.raises(ConnectionUnavailableError):
        await resolver.resolve(world.org_a, str(mine), "calendar")  # wrong kind
    with pytest.raises(ConnectionUnavailableError):
        await resolver.resolve(world.org_a, "not-a-uuid", "mail")
    with pytest.raises(ConnectionUnavailableError):
        await resolver.resolve(world.org_a, str(uuid.uuid4()), "mail")


@pytest.mark.parametrize("status", ["expired", "revoked", "error"])
async def test_unusable_connections_do_not_resolve(world: World, status: str) -> None:
    connection = world.connection(world.org_a, status=status)
    resolver = PostgresConnectionResolver(
        world.engine, world.cipher, {"mock": MockMailConnector()}, clock=lambda: NOW
    )

    with pytest.raises(ConnectionUnavailableError):
        await resolver.resolve(world.org_a, str(connection), "mail")


async def test_expiring_tokens_are_refreshed_and_stored_encrypted_again(world: World) -> None:
    mail = MockMailConnector()
    connection = world.connection(world.org_a, expires=NOW + dt.timedelta(seconds=5))
    resolver = PostgresConnectionResolver(
        world.engine, world.cipher, {"mock": mail}, clock=lambda: NOW
    )

    resolved = await resolver.resolve(world.org_a, str(connection), "mail")

    assert mail.refresh_calls == 1
    assert resolved.tokens.access_token == "mock-access-1"
    with world.engine.connect() as conn:
        blob = conn.execute(
            text("select encrypted_credentials from integration_connections where id = :i"),
            {"i": connection},
        ).scalar_one()
    assert b"mock-access-1" not in bytes(blob)  # ciphertext, never plaintext
    from agentflow_integrations import SealedCredentials

    assert world.cipher.unseal(SealedCredentials(bytes(blob), "k1")).access_token == "mock-access-1"


async def test_a_full_email_search_through_postgres_adapters(world: World) -> None:
    world.grant(world.org_a, "email.search")
    connection = world.connection(world.org_a)
    mail = MockMailConnector(newest_first=True)
    for n in range(1, 4):
        mail.add_message(f"m{n}", text=f"body {n}")
    runner = world.runner(mail)

    result = await runner.run(
        _request(world.org_a, "email.search", {"limit": 2}, connection_id=str(connection))
    )

    assert [m["message_id"] for m in result["messages"]] == ["m3", "m2"]
    assert [r["action"] for r in world.audit_rows(world.org_a)] == ["tool.succeeded"]


async def test_the_worker_starts_without_credentials_configured_and_refuses_connections(
    world: World,
) -> None:
    """Compose passes empty strings for unset keys: that must mean "not configured", not crash."""
    settings = WorkerSettings(_env_file=None, encryption_keys="", google_client_secret="")

    runner = build_tool_runner(world.engine, settings, MockProvider)
    world.grant(world.org_a, "email.search")
    connection = world.connection(world.org_a)

    with pytest.raises(ConnectionUnavailableError):
        await runner.run(
            _request(world.org_a, "email.search", {"limit": 1}, connection_id=str(connection))
        )
