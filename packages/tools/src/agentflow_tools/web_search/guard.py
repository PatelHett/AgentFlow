"""Ports for the short result cache and the per-Execution search budget (ADR-021).

The worker backs them with Redis; the in-memory adapters serve tests and a single process.
"""

import time
import uuid
from collections import OrderedDict
from collections.abc import Callable
from typing import Protocol

from agentflow_tools.web_search.model import SearchResponse


class SearchCache(Protocol):
    async def get(self, organization_id: uuid.UUID, key: str) -> SearchResponse | None: ...

    async def put(
        self, organization_id: uuid.UUID, key: str, value: SearchResponse, ttl_seconds: int
    ) -> None: ...


class SearchBudget(Protocol):
    async def consume(self, organization_id: uuid.UUID, execution_id: uuid.UUID) -> int:
        """Count one search of this Execution and return how many it has used, this one included."""
        ...


class InMemorySearchCache:
    def __init__(
        self,
        *,
        max_entries_per_organization: int = 200,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._max = max_entries_per_organization
        self._clock = clock
        self._rows: dict[uuid.UUID, OrderedDict[str, tuple[float, str]]] = {}

    async def get(self, organization_id: uuid.UUID, key: str) -> SearchResponse | None:
        entries = self._rows.get(organization_id)
        found = entries.get(key) if entries is not None else None
        if entries is None or found is None:
            return None
        if found[0] <= self._clock():
            del entries[key]
            return None
        return SearchResponse.model_validate_json(found[1])

    async def put(
        self, organization_id: uuid.UUID, key: str, value: SearchResponse, ttl_seconds: int
    ) -> None:
        entries = self._rows.setdefault(organization_id, OrderedDict())
        entries.pop(key, None)
        entries[key] = (self._clock() + ttl_seconds, value.model_dump_json())
        while len(entries) > self._max:
            entries.popitem(last=False)


class InMemorySearchBudget:
    def __init__(self) -> None:
        self._counts: dict[tuple[uuid.UUID, uuid.UUID], int] = {}

    async def consume(self, organization_id: uuid.UUID, execution_id: uuid.UUID) -> int:
        key = (organization_id, execution_id)
        self._counts[key] = self._counts.get(key, 0) + 1
        return self._counts[key]
