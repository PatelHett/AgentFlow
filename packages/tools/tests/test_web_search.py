"""ADR-021 acceptance tests for the ``web.search`` tool, through the tool runner (the seam)."""

import uuid

import pytest
from search_support import search_rig
from tool_support import identity

from agentflow_tools import ToolInputError
from agentflow_tools.web_search import MockSearchProvider, SearchLimitExceeded, SearchResult

pytestmark = pytest.mark.anyio


async def test_web_search_returns_typed_results_from_the_mock_provider() -> None:
    rig = search_rig()

    out = await rig.search({"query": "agent platforms"})

    assert out["provider"] == "mock"
    assert out["partial"] is False
    assert out["truncated"] is False
    assert out["warnings"] == []
    assert len(out["results"]) == 5
    first = out["results"][0]
    assert set(first) == {"title", "url", "snippet", "published_date", "source_engine"}
    assert first["url"].startswith("https://")
    assert first["source_engine"] == ["mock"]


async def test_results_per_query_default_to_5_and_21_is_rejected() -> None:
    rig = search_rig()

    assert len((await rig.search({"query": "q"}))["results"]) == 5
    assert len((await rig.search({"query": "q2", "max_results": 20}))["results"]) == 20
    with pytest.raises(ToolInputError, match="max_results"):
        await rig.search({"query": "q", "max_results": 21})
    with pytest.raises(ToolInputError, match="max_results"):
        await rig.search({"query": "q", "max_results": 0})
    assert len(rig.provider.requests) == 2  # the rejected calls never reached the provider


async def test_query_length_cap_is_enforced_not_truncated() -> None:
    rig = search_rig()

    await rig.search({"query": "x" * 400})
    with pytest.raises(ToolInputError, match="query"):
        await rig.search({"query": "x" * 401})
    with pytest.raises(ToolInputError, match="query"):
        await rig.search({"query": "   \n\t "})


def hit(url: str, engine: str, title: str = "t", snippet: str = "s") -> SearchResult:
    return SearchResult(title=title, url=url, snippet=snippet, source_engine=[engine])


async def test_urls_are_normalised_for_de_duplication() -> None:
    provider = MockSearchProvider(
        [
            hit("http://Example.com/a/?utm_source=x#f", "google"),
            hit("http://example.com/a", "bing"),
            hit("https://example.com:443/b?z=1&a=2&fbclid=abc&gclid=1", "bing"),
            hit("https://example.com/b/?a=2&z=1", "google"),
            hit("https://example.com/c", "google"),
        ]
    )
    rig = search_rig(provider)

    out = await rig.search({"query": "q"})

    urls = [r["url"] for r in out["results"]]
    assert urls == [
        "http://Example.com/a/?utm_source=x#f",  # the first of each normalised URL is kept as is
        "https://example.com:443/b?z=1&a=2&fbclid=abc&gclid=1",
        "https://example.com/c",
    ]
    assert out["results"][0]["source_engine"] == ["google", "bing"]
    assert out["results"][1]["source_engine"] == ["bing", "google"]


async def test_results_with_other_schemes_or_overlong_urls_are_dropped() -> None:
    provider = MockSearchProvider(
        [
            hit("javascript:alert(1)", "x"),
            hit("ftp://example.com/f", "x"),
            hit("https://example.com/" + "a" * 2049, "x"),
            hit("https://example.com/ok", "x"),
        ]
    )
    rig = search_rig(provider)

    out = await rig.search({"query": "q"})

    assert [r["url"] for r in out["results"]] == ["https://example.com/ok"]


async def test_the_per_execution_search_cap_is_enforced_before_the_call() -> None:
    rig = search_rig(max_searches=3)

    for n in range(3):
        await rig.search({"query": f"query {n}"})
    with pytest.raises(SearchLimitExceeded):
        await rig.search({"query": "query 3"})

    assert len(rig.provider.requests) == 3
    other_execution = rig.rig.request(
        "web.search",
        {"query": "query 3"},
        identity=identity(execution_id=uuid.UUID(int=0xE2)),
    )
    assert (await rig.rig.runner.run(other_execution))["provider"] == "mock"


async def test_query_is_stripped_and_control_characters_removed() -> None:
    rig = search_rig()

    await rig.search({"query": "  hello\x00 wor\x07ld\r\n "})

    assert [r.query for r in rig.provider.requests] == ["hello world"]
