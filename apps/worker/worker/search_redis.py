"""Redis adapters for ``web.search``'s short result cache and per-Execution budget (ADR-021).

Keys are namespaced and scoped by organization, so one organization never reads another's cached
results. Every key expires. The worker owns infrastructure access; the tools package stays pure.
"""

import time
import uuid
from typing import Protocol

from agentflow_tools.web_search import SearchResponse

_PREFIX = "agentflow:search"
BUDGET_TTL_SECONDS = 7 * 24 * 3600  # long after any Execution has finished


class RedisClient(Protocol):
    """The commands used (``redis.asyncio.Redis`` with ``decode_responses=True`` satisfies it)."""

    async def get(self, name: str) -> str | None: ...
    async def set(self, name: str, value: str, ex: int | None = None) -> object: ...
    async def delete(self, *names: str) -> int: ...
    async def incr(self, name: str) -> int: ...
    async def expire(self, name: str, seconds: int) -> object: ...
    async def zadd(self, name: str, mapping: dict[str, float]) -> int: ...
    async def zcard(self, name: str) -> int: ...
    async def zrange(self, name: str, start: int, end: int) -> list[str]: ...
    async def zrem(self, name: str, *members: str) -> int: ...


class RedisSearchCache:
    def __init__(self, client: RedisClient, *, max_entries_per_organization: int = 200) -> None:
        self._redis = client
        self._max = max_entries_per_organization

    @staticmethod
    def _key(organization_id: uuid.UUID, key: str) -> str:
        return f"{_PREFIX}:cache:{organization_id}:{key}"

    @staticmethod
    def _index(organization_id: uuid.UUID) -> str:
        return f"{_PREFIX}:index:{organization_id}"

    async def get(self, organization_id: uuid.UUID, key: str) -> SearchResponse | None:
        raw = await self._redis.get(self._key(organization_id, key))
        return None if raw is None else SearchResponse.model_validate_json(raw)

    async def put(
        self, organization_id: uuid.UUID, key: str, value: SearchResponse, ttl_seconds: int
    ) -> None:
        await self._redis.set(
            self._key(organization_id, key), value.model_dump_json(), ex=ttl_seconds
        )
        index = self._index(organization_id)
        await self._redis.zadd(index, {key: time.time()})
        await self._redis.expire(index, ttl_seconds)
        excess = await self._redis.zcard(index) - self._max
        if excess > 0:  # evict the oldest entries beyond the per-organization limit
            oldest = await self._redis.zrange(index, 0, excess - 1)
            await self._redis.zrem(index, *oldest)
            await self._redis.delete(*(self._key(organization_id, k) for k in oldest))


class RedisSearchBudget:
    def __init__(self, client: RedisClient) -> None:
        self._redis = client

    async def consume(self, organization_id: uuid.UUID, execution_id: uuid.UUID) -> int:
        key = f"{_PREFIX}:budget:{organization_id}:{execution_id}"
        used = await self._redis.incr(key)
        if used == 1:
            await self._redis.expire(key, BUDGET_TTL_SECONDS)
        return used
