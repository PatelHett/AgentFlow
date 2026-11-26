"""ADR-021: the Redis adapters of the search cache and budget (fake client; one live check)."""

import os
import uuid
from collections.abc import AsyncIterator
from typing import Any

import pytest
import redis.asyncio

from agentflow_tools.web_search import SearchResponse, SearchResult
from worker.search_redis import RedisSearchBudget, RedisSearchCache

pytestmark = pytest.mark.anyio

ORG = uuid.UUID(int=1)
OTHER_ORG = uuid.UUID(int=2)
EXECUTION = uuid.UUID(int=9)


class FakeRedis:
    """The few Redis commands the adapters use, with a controllable clock."""

    def __init__(self) -> None:
        self.now = 1000.0
        self.values: dict[str, tuple[str, float | None]] = {}
        self.zsets: dict[str, dict[str, float]] = {}
        self.ttls: dict[str, int] = {}

    def _alive(self, key: str) -> bool:
        found = self.values.get(key)
        return found is not None and (found[1] is None or found[1] > self.now)

    async def get(self, name: str) -> str | None:
        return self.values[name][0] if self._alive(name) else None

    async def set(self, name: str, value: str, ex: int | None = None) -> None:
        self.values[name] = (value, None if ex is None else self.now + ex)

    async def delete(self, *names: str) -> int:
        return sum(self.values.pop(n, None) is not None for n in names)

    async def incr(self, name: str) -> int:
        current = int(self.values[name][0]) if name in self.values else 0
        self.values[name] = (
            str(current + 1),
            self.values[name][1] if name in self.values else None,
        )
        return current + 1

    async def expire(self, name: str, seconds: int) -> bool:
        self.ttls[name] = seconds
        return True

    async def zadd(self, name: str, mapping: dict[str, float]) -> int:
        self.zsets.setdefault(name, {}).update(mapping)
        return len(mapping)

    async def zcard(self, name: str) -> int:
        return len(self.zsets.get(name, {}))

    async def zrange(self, name: str, start: int, end: int) -> list[str]:
        ordered = sorted(self.zsets.get(name, {}), key=lambda m: self.zsets[name][m])
        return ordered[start : end + 1]

    async def zrem(self, name: str, *members: str) -> int:
        return sum(self.zsets.get(name, {}).pop(m, None) is not None for m in members)


def response(title: str = "t") -> SearchResponse:
    return SearchResponse(
        provider="searxng",
        results=[SearchResult(title=title, url="https://example.com/a", snippet="s")],
    )


async def test_cache_round_trips_per_organization_and_expires() -> None:
    fake = FakeRedis()
    cache = RedisSearchCache(fake)

    await cache.put(ORG, "k1", response(), ttl_seconds=600)

    assert await cache.get(ORG, "k1") == response()
    assert await cache.get(OTHER_ORG, "k1") is None
    assert await cache.get(ORG, "other") is None
    fake.now += 601
    assert await cache.get(ORG, "k1") is None


async def test_cache_keeps_at_most_200_entries_per_organization() -> None:
    fake = FakeRedis()
    cache = RedisSearchCache(fake, max_entries_per_organization=3)

    for n in range(5):
        fake.now += 1
        await cache.put(ORG, f"k{n}", response(f"t{n}"), ttl_seconds=600)

    assert [await cache.get(ORG, f"k{n}") is not None for n in range(5)] == [
        False,
        False,
        True,
        True,
        True,
    ]


async def test_budget_counts_per_execution_and_expires_the_counter() -> None:
    fake = FakeRedis()
    budget = RedisSearchBudget(fake)

    assert [await budget.consume(ORG, EXECUTION) for _ in range(3)] == [1, 2, 3]
    assert await budget.consume(ORG, uuid.UUID(int=10)) == 1
    assert await budget.consume(OTHER_ORG, EXECUTION) == 1
    assert len(fake.ttls) == 3  # every counter expires


@pytest.fixture
async def live_redis() -> AsyncIterator[Any]:
    url = os.environ.get("AGENTFLOW_TEST_REDIS_URL", "redis://localhost:6380/0")
    client = redis.asyncio.from_url(url, decode_responses=True, socket_connect_timeout=1)
    try:
        await client.ping()
    except Exception:
        pytest.skip("no Redis at AGENTFLOW_TEST_REDIS_URL (default localhost:6380)")
    yield client
    await client.aclose()


async def test_adapters_work_against_a_real_redis(live_redis: Any) -> None:  # noqa: ANN401
    org = uuid.uuid4()  # unique keys: nothing else shares them
    execution = uuid.uuid4()
    cache = RedisSearchCache(live_redis)
    budget = RedisSearchBudget(live_redis)
    try:
        await cache.put(org, "k", response(), ttl_seconds=30)
        assert await cache.get(org, "k") == response()
        assert [await budget.consume(org, execution) for _ in range(2)] == [1, 2]
    finally:
        async for key in live_redis.scan_iter(match=f"agentflow:search:*{org}*"):
            await live_redis.delete(key)
