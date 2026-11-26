"""Helpers for the web.search tests: a rig with the built-in tools and a fake Search Provider."""

import uuid
from dataclasses import dataclass
from typing import Any

from tool_support import ORG_A, Rig

from agentflow_tools import (
    InMemoryAuditSink,
    InMemoryIdempotencyStore,
    InMemoryToolPermissions,
    ToolRunner,
)
from agentflow_tools.builtin import BuiltinDependencies, default_tool_registry
from agentflow_tools.web_search import (
    InMemorySearchBudget,
    InMemorySearchCache,
    MockSearchProvider,
    WebSearchDependencies,
)


@dataclass
class SearchRig:
    rig: Rig
    provider: MockSearchProvider
    cache: InMemorySearchCache | None
    budget: InMemorySearchBudget

    async def search(self, arguments: dict[str, Any], *, org: uuid.UUID = ORG_A) -> dict[str, Any]:
        return await self.rig.runner.run(self.rig.request("web.search", arguments, org))


def search_rig(
    provider: MockSearchProvider | None = None,
    *,
    cache: bool = True,
    max_searches: int = 10,
) -> SearchRig:
    provider = provider or MockSearchProvider()
    search_cache = InMemorySearchCache() if cache else None
    budget = InMemorySearchBudget()
    registry = default_tool_registry(
        BuiltinDependencies(
            web_search=WebSearchDependencies(
                provider=provider,
                cache=search_cache,
                budget=budget,
                max_searches_per_execution=max_searches,
            )
        )
    )
    permissions = InMemoryToolPermissions({ORG_A: {"web.search"}})
    audit = InMemoryAuditSink()
    idempotency = InMemoryIdempotencyStore()
    runner = ToolRunner(registry, permissions, audit, idempotency=idempotency)
    return SearchRig(
        Rig(registry, permissions, audit, idempotency, runner), provider, search_cache, budget
    )
