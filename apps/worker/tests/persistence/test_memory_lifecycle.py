"""ADR-026 acceptance tests: scopes, ownership, listing (Tool seam, real Postgres)."""

import pytest
from memory_support import MemoryWorld
from pg_fixtures import engine, store, throwaway_database  # noqa: F401
from sqlalchemy import Engine

from agentflow_tools import MemoryScopeUnavailable

pytestmark = pytest.mark.anyio


@pytest.fixture
def world(engine: Engine) -> MemoryWorld:  # noqa: F811
    return MemoryWorld(engine)


def _entry(scope: str, key: str = "k", namespace: str = "ns", **extra: object) -> dict[str, object]:
    return {"scope": scope, "namespace": namespace, "key": key, **extra}


@pytest.mark.parametrize("final", ["COMPLETED", "FAILED", "CANCELLED"])
async def test_session_memory_is_invisible_to_the_next_execution_and_deleted_at_the_end(
    world: MemoryWorld, final: str
) -> None:
    first, second = world.execution(), world.execution()
    await world.call("memory.write", {**_entry("session"), "value": "scratch"}, execution=first)

    other = await world.call("memory.read", _entry("session"), execution=second)
    assert other["found"] is False

    world.finish(first, final)
    assert world.rows("scope = 'session' AND execution_id = :e", e=first) == []


async def test_persistent_memory_survives_executions_and_user_entries_stay_private(
    world: MemoryWorld,
) -> None:
    by_alice, by_alice_again = world.execution(user=world.alice), world.execution(user=world.alice)
    by_bob, scheduled = world.execution(user=world.bob), world.execution(user=None)
    shared = _entry("persistent", "shared")
    mine = _entry("persistent", "mine", owner="user")
    await world.call("memory.write", {**shared, "value": "for all"}, execution=by_alice)
    await world.call("memory.write", {**mine, "value": "alice only"}, execution=by_alice)

    assert (await world.call("memory.read", shared, execution=by_bob))["value"] == "for all"
    assert (await world.call("memory.read", mine, execution=by_alice_again))[
        "value"
    ] == "alice only"
    assert (await world.call("memory.read", mine, execution=by_bob))["found"] is False
    with pytest.raises(MemoryScopeUnavailable):
        await world.call("memory.read", mine, execution=scheduled)


async def test_list_returns_metadata_without_values_and_paginates(world: MemoryWorld) -> None:
    execution = world.execution()
    for n in range(5):
        await world.call(
            "memory.write",
            {**_entry("session", f"k{n}", "a"), "value": "secret-value"},
            execution=execution,
        )
    await world.call(
        "memory.write", {**_entry("session", "x", "b"), "value": "v"}, execution=execution
    )

    first = await world.call("memory.list", {"scope": "session", "limit": 4}, execution=execution)
    second = await world.call(
        "memory.list",
        {"scope": "session", "limit": 4, "cursor": first["next_cursor"]},
        execution=execution,
    )
    only_b = await world.call(
        "memory.list", {"scope": "session", "namespace": "b"}, execution=execution
    )

    assert [e["key"] for e in first["entries"]] == ["k0", "k1", "k2", "k3"]
    assert [e["key"] for e in second["entries"]] == ["k4", "x"]
    assert second["next_cursor"] is None
    assert all(set(e) == {"namespace", "key", "size", "updated_at"} for e in first["entries"])
    assert first["entries"][0]["size"] == len("secret-value")
    assert "secret-value" not in str(first)
    assert [e["key"] for e in only_b["entries"]] == ["x"]
