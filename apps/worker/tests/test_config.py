import pytest

from agentflow_tools.web_search import MockSearchProvider
from agentflow_tools.web_search.searxng import SearxngProvider
from worker.config import WorkerSettings
from worker.search_redis import RedisSearchBudget, RedisSearchCache
from worker.tool_wiring import build_web_search_dependencies


def test_defaults_point_at_local_temporal(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("AGENTFLOW_TEMPORAL_ADDRESS", raising=False)  # `make ci` exports its own
    settings = WorkerSettings(_env_file=None)

    assert settings.temporal_address == "localhost:7233"
    assert settings.temporal_namespace == "default"
    assert settings.task_queue == "agentflow-executions"


def test_web_search_is_configured_by_trusted_worker_settings() -> None:
    settings = WorkerSettings(_env_file=None)

    assert settings.search_provider == "searxng"
    assert settings.searxng_url == "http://searxng:8080"
    assert settings.search_cache_enabled is True
    assert settings.search_cache_ttl_seconds == 600
    assert settings.search_max_per_execution == 10


def test_web_search_dependencies_follow_the_settings() -> None:
    searxng = build_web_search_dependencies(WorkerSettings(_env_file=None))
    assert isinstance(searxng.provider, SearxngProvider)
    assert searxng.cache is not None
    assert searxng.max_searches_per_execution == 10

    mock = build_web_search_dependencies(WorkerSettings(_env_file=None, search_provider="mock"))
    assert isinstance(mock.provider, MockSearchProvider)

    off = build_web_search_dependencies(
        WorkerSettings(_env_file=None, search_cache_enabled=False, search_max_per_execution=3)
    )
    assert off.cache is None
    assert off.max_searches_per_execution == 3

    shared = build_web_search_dependencies(
        WorkerSettings(_env_file=None, redis_url="redis://redis:6379/0")
    )
    assert isinstance(shared.cache, RedisSearchCache)
    assert isinstance(shared.budget, RedisSearchBudget)


def test_temporal_address_comes_from_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AGENTFLOW_TEMPORAL_ADDRESS", "temporal:7233")

    assert WorkerSettings(_env_file=None).temporal_address == "temporal:7233"
