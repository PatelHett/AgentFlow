"""ADR-021 acceptance tests for the ``web.search`` tool, through the tool runner (the seam)."""

import pytest
from search_support import search_rig

from agentflow_tools import ToolInputError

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


async def test_query_is_stripped_and_control_characters_removed() -> None:
    rig = search_rig()

    await rig.search({"query": "  hello\x00 wor\x07ld\r\n "})

    assert [r.query for r in rig.provider.requests] == ["hello world"]
