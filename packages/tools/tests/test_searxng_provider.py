"""ADR-021: the SearXNG adapter against a fake transport (no network, no container)."""

from typing import Any

import httpx
import pytest

from agentflow_tools.web_search import (
    SearchEngineBlocked,
    SearchProviderError,
    SearchProviderUnavailable,
    SearchRequest,
    SearchTimeout,
)
from agentflow_tools.web_search.searxng import SearxngProvider

pytestmark = pytest.mark.anyio

REQUEST = SearchRequest(query="agent platforms", max_results=5, language="en")


def provider(handler: Any) -> SearxngProvider:  # noqa: ANN401
    return SearxngProvider("http://searxng:8080", transport=httpx.MockTransport(handler))


def json_response(body: dict[str, Any], status: int = 200) -> httpx.Response:
    return httpx.Response(status, json=body)


async def test_searxng_json_becomes_typed_results_and_engine_statuses() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return json_response(
            {
                "results": [
                    {
                        "title": "A",
                        "url": "https://example.com/a",
                        "content": "about a",
                        "publishedDate": "2025-01-02T00:00:00",
                        "engine": "duckduckgo",
                        "engines": ["duckduckgo", "brave"],
                    },
                    {"title": "B", "url": "https://example.com/b", "engine": "brave"},
                ],
                "unresponsive_engines": [
                    ["google", "Suspended: access denied"],
                    ["bing", "timeout"],
                    ["qwant", "HTTP error"],
                ],
            }
        )

    response = await provider(handler).search(REQUEST)

    assert response.provider == "searxng"
    first, second = response.results
    assert (first.title, first.url, first.snippet) == ("A", "https://example.com/a", "about a")
    assert first.published_date == "2025-01-02T00:00:00"
    assert first.source_engine == ["duckduckgo", "brave"]
    assert second.snippet == ""
    assert second.published_date is None
    statuses = {e.engine: e.error for e in response.engines}
    assert statuses == {
        "duckduckgo": None,
        "brave": None,
        "google": "blocked",
        "bing": "timeout",
        "qwant": "error",
    }
    (call,) = seen
    assert call.url.host == "searxng"
    assert call.url.path == "/search"
    assert dict(call.url.params) == {
        "q": "agent platforms",
        "format": "json",
        "language": "en",
        "safesearch": "1",
    }


async def test_a_timeout_is_a_search_timeout() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("slow", request=request)

    with pytest.raises(SearchTimeout):
        await provider(handler).search(REQUEST)


@pytest.mark.parametrize("status", [500, 502, 503])
async def test_a_down_or_failing_service_is_unavailable(status: int) -> None:
    with pytest.raises(SearchProviderUnavailable):
        await provider(lambda r: httpx.Response(status)).search(REQUEST)


async def test_a_refused_connection_is_unavailable() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused", request=request)

    with pytest.raises(SearchProviderUnavailable):
        await provider(handler).search(REQUEST)


async def test_a_rate_limited_instance_is_blocked() -> None:
    with pytest.raises(SearchEngineBlocked):
        await provider(lambda r: httpx.Response(429)).search(REQUEST)


@pytest.mark.parametrize(
    "response",
    [
        httpx.Response(200, text="<html>not json</html>"),
        httpx.Response(200, json=["not", "an", "object"]),
        httpx.Response(200, json={"no_results_key": True}),
        httpx.Response(200, json={"results": [{"title": "no url"}]}),
        httpx.Response(403),  # JSON output disabled in the instance
    ],
)
async def test_a_malformed_response_is_a_provider_error(response: httpx.Response) -> None:
    with pytest.raises(SearchProviderError):
        await provider(lambda r: response).search(REQUEST)
