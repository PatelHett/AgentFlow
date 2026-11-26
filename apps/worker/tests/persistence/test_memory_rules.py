"""ADR-026 acceptance tests: validation, caps, retention, switch, isolation, approvals, audit."""

import asyncio
import uuid
from typing import Any

import pytest
from memory_support import MemoryWorld
from pg_fixtures import engine, store, throwaway_database  # noqa: F401
from sqlalchemy import Engine, text
from sqlalchemy.exc import IntegrityError

from agentflow_tools import (
    ApprovalRequiredError,
    MemoryDisabled,
    MemoryKeyInvalid,
    MemoryQuotaExceeded,
    MemoryValueInvalid,
    MemoryValueTooLarge,
    ToolInputError,
    ToolPermissionError,
)

pytestmark = pytest.mark.anyio


@pytest.fixture
def world(engine: Engine) -> MemoryWorld:  # noqa: F811
    return MemoryWorld(engine)


def _w(
    key: str = "k", namespace: str = "ns", value: str = "v", scope: str = "session", **x: object
) -> dict[str, object]:
    return {"scope": scope, "namespace": namespace, "key": key, "value": value, **x}


@pytest.mark.parametrize(
    ("arguments", "error"),
    [
        (_w(key="k" * 129), MemoryKeyInvalid),
        (_w(namespace="n" * 65), MemoryKeyInvalid),
        (_w(key="has space"), MemoryKeyInvalid),
        (_w(value="x" * 8193), MemoryValueTooLarge),
        (_w(value="é" * 4097), MemoryValueTooLarge),  # 8,194 bytes: bytes, not characters
        (_w(value=""), MemoryValueInvalid),
        (_w(value="a\x00b"), MemoryValueInvalid),
        (_w(scope="persistent", ttl_days=91), MemoryValueInvalid),
        (_w(scope="persistent", ttl_days=0), MemoryValueInvalid),
    ],
)
async def test_invalid_input_is_rejected_with_a_typed_error_and_nothing_is_written(
    world: MemoryWorld, arguments: dict[str, object], error: type[Exception]
) -> None:
    with pytest.raises(error) as info:
        await world.call("memory.write", arguments, execution=world.execution())

    assert world.rows("organization_id = :o", o=world.org_a) == []
    assert "x" * 50 not in str(info.value)  # the value is never echoed


async def test_the_namespace_cap_and_the_namespaces_per_owner_cap(world: MemoryWorld) -> None:
    execution = world.execution()
    for n in range(200):
        await world.call("memory.write", _w(key=f"k{n}", value="v"), execution=execution)
    with pytest.raises(MemoryQuotaExceeded, match="200 of 200"):
        await world.call("memory.write", _w(key="one-more"), execution=execution)
    # replacing an existing entry is not a new entry
    assert (await world.call("memory.write", _w(key="k0", value="w"), execution=execution))[
        "replaced"
    ]

    other = world.execution()
    for n in range(50):
        await world.call("memory.write", _w(namespace=f"n{n}"), execution=other)
    with pytest.raises(MemoryQuotaExceeded, match="namespaces"):
        await world.call("memory.write", _w(namespace="n-extra"), execution=other)


async def test_the_session_cap_the_organization_cap_and_concurrent_writers(
    world: MemoryWorld,
) -> None:
    execution = world.execution()
    for n in range(200):
        await world.call(
            "memory.write", _w(namespace=f"n{n % 40}", key=f"k{n}"), execution=execution
        )
    with pytest.raises(MemoryQuotaExceeded, match="session"):
        await world.call("memory.write", _w(namespace="n1", key="extra"), execution=execution)

    # Free plan: 5,000 persistent entries per organization. Seed 4,998 directly, then race.
    with world.engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO memory_entries (organization_id, scope, namespace, key, value, "
                "provenance, expires_at) SELECT :o, 'persistent', 'bulk' || (i / 200), 'k' || i, "
                "'v', '{}', clock_timestamp() + interval '1 day' FROM generate_series(1, 4998) i"
            ),
            {"o": world.org_a},
        )
    results = await asyncio.gather(
        *[
            world.call(
                "memory.write",
                _w(scope="persistent", namespace="race", key=f"r{n}"),
                execution=execution,
            )
            for n in range(6)
        ],
        return_exceptions=True,
    )

    assert sum(isinstance(r, MemoryQuotaExceeded) for r in results) == 4
    total = world.rows("organization_id = :o AND scope = 'persistent'", o=world.org_a)
    assert len(total) == 5000


async def test_persistent_entries_expire_after_the_ttl_and_the_sweep_deletes_them(
    world: MemoryWorld,
) -> None:
    execution = world.execution()
    await world.call("memory.write", _w(scope="persistent", key="default"), execution=execution)
    await world.call(
        "memory.write", _w(scope="persistent", key="short", ttl_days=7), execution=execution
    )
    [default] = world.rows("key = 'default'")
    [short] = world.rows("key = 'short'")
    with world.engine.connect() as conn:
        days = conn.execute(
            text("select extract(epoch from (:a - clock_timestamp())) / 86400"),
            {"a": default["expires_at"]},
        ).scalar_one()
    assert 89.9 < float(days) < 90.1
    assert short["expires_at"] < default["expires_at"]

    world.age(8)  # the short one is now expired, the default one is not

    async def read(key: str) -> dict[str, Any]:
        return await world.call(
            "memory.read",
            {"scope": "persistent", "namespace": "ns", "key": key},
            execution=execution,
        )

    assert (await read("short"))["found"] is False
    assert (await read("default"))["found"] is True
    listed = await world.call("memory.list", {"scope": "persistent"}, execution=execution)
    assert [e["key"] for e in listed["entries"]] == ["default"]
    assert len(world.rows("key = 'short'")) == 1  # still physically there

    assert world.store.purge_expired() >= 1
    assert world.rows("key = 'short'") == []
    # an expired key can be written again before the sweep ran
    await world.call(
        "memory.write", _w(scope="persistent", key="again", ttl_days=1), execution=execution
    )
    world.age(2)
    assert (
        await world.call("memory.write", _w(scope="persistent", key="again"), execution=execution)
    )["replaced"] is False


async def test_isolation_between_organizations(world: MemoryWorld) -> None:
    mine = world.execution(world.org_a)
    theirs = world.execution(world.org_b)
    await world.call("memory.write", _w(scope="persistent", value="a-secret"), execution=mine)

    read = await world.call(
        "memory.read",
        {"scope": "persistent", "namespace": "ns", "key": "k"},
        org=world.org_b,
        execution=theirs,
    )
    assert read["found"] is False
    with pytest.raises(ToolInputError):  # ids are not part of any Tool input
        await world.call(
            "memory.read",
            {
                "scope": "persistent",
                "namespace": "ns",
                "key": "k",
                "organization_id": str(world.org_a),
            },
            org=world.org_b,
            execution=theirs,
        )
    # a session read with another organization's execution id finds nothing
    cross = await world.call(
        "memory.read",
        {"scope": "session", "namespace": "ns", "key": "k"},
        org=world.org_b,
        execution=mine,
    )
    assert cross["found"] is False

    insert = (
        "INSERT INTO memory_entries (organization_id, scope, {col}, namespace, key, value, "
        "provenance, expires_at) VALUES (:o, :scope, :ref, 'n', 'k', 'v', '{{}}', {exp})"
    )
    with pytest.raises(IntegrityError), world.engine.begin() as conn:  # execution of org A in org B
        conn.execute(
            text(insert.format(col="execution_id", exp="NULL")),
            {"o": world.org_b, "scope": "session", "ref": mine},
        )
    with pytest.raises(IntegrityError), world.engine.begin() as conn:  # member of org A in org B
        conn.execute(
            text(insert.format(col="user_id", exp="clock_timestamp()")),
            {"o": world.org_b, "scope": "persistent", "ref": world.alice},
        )


async def test_switching_memory_off_fails_every_tool_and_keeps_the_entries(
    world: MemoryWorld,
) -> None:
    execution = world.execution()
    await world.call("memory.write", _w(scope="persistent"), execution=execution)
    world.enable(world.org_a, False)

    entry = {"scope": "persistent", "namespace": "ns", "key": "k"}
    for tool, arguments in [
        ("memory.read", entry),
        ("memory.write", {**entry, "value": "v"}),
        ("memory.delete", entry),
        ("memory.list", {"scope": "persistent"}),
    ]:
        with pytest.raises(MemoryDisabled):
            await world.call(tool, arguments, execution=execution)
    assert len(world.rows("scope = 'persistent'")) == 1


async def test_memory_is_off_by_default(world: MemoryWorld) -> None:
    org = world.org_b
    with world.engine.begin() as conn:
        conn.execute(
            text("delete from organization_memory_settings where organization_id = :o"), {"o": org}
        )
    with pytest.raises(MemoryDisabled):
        await world.call(
            "memory.list", {"scope": "session"}, org=org, execution=world.execution(org)
        )


async def test_persistent_writes_and_deletes_need_an_approval_session_writes_do_not(
    world: MemoryWorld,
) -> None:
    execution = world.execution()
    persistent = {"scope": "persistent", "namespace": "ns", "key": "k"}
    with pytest.raises(ApprovalRequiredError):
        await world.runner.run(
            world.request(
                "memory.write", {**persistent, "value": "v"}, execution=execution, approved=False
            )
        )
    with pytest.raises(ApprovalRequiredError):
        await world.runner.run(
            world.request("memory.delete", persistent, execution=execution, approved=False)
        )
    assert world.rows() == []

    session = {"scope": "session", "namespace": "ns", "key": "k"}

    async def ask(tool: str, args: dict[str, Any]) -> bool:
        return await world.runner.needs_approval(world.request(tool, args, execution=execution))

    assert await ask("memory.write", {**session, "value": "v"}) is False
    assert await ask("memory.delete", session) is False
    assert await ask("memory.write", {**persistent, "value": "v"}) is True
    assert await ask("memory.delete", persistent) is True
    assert await ask("memory.read", persistent) is False  # reading never needs one
    assert await ask("memory.list", {"scope": "persistent"}) is False
    await world.runner.run(
        world.request(
            "memory.write", {**session, "value": "v"}, execution=execution, approved=False
        )
    )


async def test_an_agent_without_the_grant_is_denied(world: MemoryWorld) -> None:
    world.permissions.revoke(world.org_a, "memory.write")
    with pytest.raises(ToolPermissionError):
        await world.call("memory.write", _w(), execution=world.execution())


async def test_the_audit_row_keeps_size_and_hash_never_the_value(world: MemoryWorld) -> None:
    await world.call("memory.write", _w(value="my private note"), execution=world.execution())

    [entry] = [e for e in world.audit.entries if e.tool == "memory.write"]
    assert entry.outcome == "succeeded"
    assert "value" not in entry.arguments
    assert entry.arguments["value_size"] == len("my private note")
    assert len(entry.arguments["value_sha256"]) == 64
    assert "private" not in str(entry)


async def test_cancelling_a_write_leaves_the_whole_entry_or_none(world: MemoryWorld) -> None:
    execution = world.execution()
    task = asyncio.create_task(
        world.call("memory.write", _w(value="x" * 8000, scope="persistent"), execution=execution)
    )
    await asyncio.sleep(0)
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)
    await asyncio.sleep(0.3)  # the worker thread finishes its one transaction

    rows = world.rows("scope = 'persistent'")
    assert len(rows) in (0, 1)
    assert all(r["value"] == "x" * 8000 for r in rows)


def test_unused_import_guard() -> None:
    assert uuid.UUID(int=0).int == 0
