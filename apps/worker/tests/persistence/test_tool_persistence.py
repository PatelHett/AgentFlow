"""Seams 2 and 4 against the real migrated Postgres: grants, audit log, idempotency, connections.

The tool registry runs with the worker's Postgres adapters; rows are read back with plain SQL.
"""

import datetime as dt
import uuid

import httpx
import pytest
from pg_fixtures import engine, store, throwaway_database  # noqa: F401
from sqlalchemy import Engine, text
from sqlalchemy.exc import DBAPIError

from agentflow_integrations import MockMailConnector
from agentflow_llm import MockProvider
from agentflow_tools import (
    ConnectionUnavailableError,
    ToolRegistry,
    ToolRunner,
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

from tool_world import NOW, World  # noqa: E402


@pytest.fixture
def world(engine: Engine) -> World:
    return World(engine)


def _request(
    org: uuid.UUID,
    tool: str,
    arguments: dict[str, object],
    *,
    acting: uuid.UUID | None = None,
    **kwargs: object,
) -> ToolRequest:
    # With `acting` the request has no execution row, so the caller's claim of who acts is used
    # (the resolver reads the acting user from the execution when there is one: ADR-033).
    identity = ToolIdentity(
        org,
        "system",
        None if acting else uuid.uuid4(),
        "node-1",
        actor_user_id=acting,
    )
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

    resolved = await resolver.resolve(world.org_a, str(mine), "mail", acting_user_id=world.user)

    assert resolved.tokens.access_token == "access-1"
    with pytest.raises(ConnectionUnavailableError):
        await resolver.resolve(
            world.org_b, str(mine), "mail", acting_user_id=world.user
        )  # someone else's connection
    with pytest.raises(ConnectionUnavailableError):
        await resolver.resolve(
            world.org_a, str(mine), "calendar", acting_user_id=world.user
        )  # wrong kind
    with pytest.raises(ConnectionUnavailableError):
        await resolver.resolve(world.org_a, "not-a-uuid", "mail", acting_user_id=world.user)
    with pytest.raises(ConnectionUnavailableError):
        await resolver.resolve(world.org_a, str(uuid.uuid4()), "mail", acting_user_id=world.user)


@pytest.mark.parametrize("status", ["expired", "revoked", "error"])
async def test_unusable_connections_do_not_resolve(world: World, status: str) -> None:
    connection = world.connection(world.org_a, status=status)
    resolver = PostgresConnectionResolver(
        world.engine, world.cipher, {"mock": MockMailConnector()}, clock=lambda: NOW
    )

    with pytest.raises(ConnectionUnavailableError):
        await resolver.resolve(world.org_a, str(connection), "mail", acting_user_id=world.user)


async def test_expiring_tokens_are_refreshed_and_stored_encrypted_again(world: World) -> None:
    mail = MockMailConnector()
    connection = world.connection(world.org_a, expires=NOW + dt.timedelta(seconds=5))
    resolver = PostgresConnectionResolver(
        world.engine, world.cipher, {"mock": mail}, clock=lambda: NOW
    )

    resolved = await resolver.resolve(
        world.org_a, str(connection), "mail", acting_user_id=world.user
    )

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
        _request(
            world.org_a,
            "email.search",
            {"limit": 2},
            connection_id=str(connection),
            acting=world.user,
        )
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
            _request(
                world.org_a,
                "email.search",
                {"limit": 1},
                connection_id=str(connection),
                acting=world.user,
            )
        )
