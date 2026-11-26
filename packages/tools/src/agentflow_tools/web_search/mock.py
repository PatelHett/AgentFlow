"""``MockSearchProvider``: deterministic, no network. For tests and local runs."""

import re

from agentflow_tools.web_search.model import (
    EngineStatus,
    SearchRequest,
    SearchResponse,
    SearchResult,
)


class MockSearchProvider:
    name = "mock"

    def __init__(
        self,
        results: list[SearchResult] | None = None,
        *,
        engines: list[EngineStatus] | None = None,
        error: Exception | None = None,
    ) -> None:
        self._results = results
        self._engines = engines or []
        self._error = error
        self.requests: list[SearchRequest] = []

    async def search(self, request: SearchRequest) -> SearchResponse:
        self.requests.append(request)
        if self._error is not None:
            raise self._error
        if self._results is not None:
            return SearchResponse(provider=self.name, results=self._results, engines=self._engines)
        slug = re.sub(r"[^a-z0-9]+", "-", request.query.lower()).strip("-")
        results = [
            SearchResult(
                title=f"Result {i} for {request.query}",
                url=f"https://example.test/{slug}/{i}",
                snippet=f"Snippet {i} about {request.query}",
                source_engine=["mock"],
            )
            for i in range(1, request.max_results + 1)
        ]
        return SearchResponse(provider=self.name, results=results, engines=self._engines)
