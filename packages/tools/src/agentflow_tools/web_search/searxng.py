"""``SearxngProvider``: the first Search Provider (ADR-021), a self-hosted SearXNG instance.

The worker reaches it by compose service name on an internal network; the base URL is trusted
worker configuration. Engine failures reported by SearXNG become ``EngineStatus`` entries so the
tool can return partial results; transport failures become the normalized errors.
"""

from typing import Any

import httpx
from pydantic import ValidationError

from agentflow_tools.web_search.errors import (
    SearchEngineBlocked,
    SearchProviderError,
    SearchProviderUnavailable,
    SearchTimeout,
)
from agentflow_tools.web_search.model import (
    EngineFailure,
    EngineStatus,
    SearchRequest,
    SearchResponse,
    SearchResult,
)

PROVIDER_TIMEOUT_SECONDS = 8.0
MAX_RESPONSE_BYTES = 2_000_000
_BLOCKED_HINTS = ("suspended", "access denied", "captcha", "too many requests", "rate")


def _engine_error(reason: str) -> EngineFailure:
    lowered = reason.lower()
    if "timeout" in lowered:
        return "timeout"
    if any(hint in lowered for hint in _BLOCKED_HINTS):
        return "blocked"
    return "error"


class SearxngProvider:
    name = "searxng"

    def __init__(
        self,
        base_url: str,
        *,
        timeout_seconds: float = PROVIDER_TIMEOUT_SECONDS,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._base_url = base_url.rstrip("/")
        self._timeout = timeout_seconds
        self._transport = transport

    async def search(self, request: SearchRequest) -> SearchResponse:
        params = {"q": request.query, "format": "json", "safesearch": "1"}
        if request.language:
            params["language"] = request.language
        try:
            async with httpx.AsyncClient(
                timeout=httpx.Timeout(self._timeout),
                follow_redirects=False,
                transport=self._transport,
            ) as client:
                response = await client.get(f"{self._base_url}/search", params=params)
        except httpx.TimeoutException:
            raise SearchTimeout("the search provider timed out") from None
        except httpx.TransportError:
            raise SearchProviderUnavailable("the search provider is unreachable") from None
        return self._parse(response)

    def _parse(self, response: httpx.Response) -> SearchResponse:
        status = response.status_code
        if status == 429:
            raise SearchEngineBlocked("the search provider is rate limiting this instance")
        if status >= 500:
            raise SearchProviderUnavailable("the search provider is unavailable")
        if status != 200:
            raise SearchProviderError(f"the search provider answered HTTP {status}")
        if len(response.content) > MAX_RESPONSE_BYTES:
            raise SearchProviderError("the search provider response is too large")
        try:
            body: Any = response.json()
        except ValueError:
            raise SearchProviderError("the search provider response is not JSON") from None
        if not isinstance(body, dict) or not isinstance(body.get("results"), list):
            raise SearchProviderError("the search provider response has no results list")
        try:
            results = [self._result(item) for item in body["results"]]
            failed = [
                EngineStatus(engine=str(entry[0]), error=_engine_error(str(entry[1])))
                for entry in body.get("unresponsive_engines") or []
            ]
        except (KeyError, TypeError, IndexError, ValidationError):
            raise SearchProviderError("the search provider response is malformed") from None
        answered = {engine for r in results for engine in r.source_engine}
        engines = [EngineStatus(engine=e) for e in sorted(answered, key=_order(results))] + failed
        return SearchResponse(provider=self.name, results=results, engines=engines)

    @staticmethod
    def _result(item: Any) -> SearchResult:  # noqa: ANN401
        engines = item.get("engines") or ([item["engine"]] if item.get("engine") else [])
        published = item.get("publishedDate")
        return SearchResult(
            title=str(item.get("title") or ""),
            url=item["url"],
            snippet=str(item.get("content") or ""),
            published_date=str(published) if published else None,
            source_engine=[str(e) for e in engines],
        )


def _order(results: list[SearchResult]) -> Any:  # noqa: ANN401
    """Engines in the order they first appear in the results (a stable, readable order)."""
    first: dict[str, int] = {}
    for result in results:
        for engine in result.source_engine:
            first.setdefault(engine, len(first))
    return first.__getitem__
