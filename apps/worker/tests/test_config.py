import pytest

from worker.config import WorkerSettings


def test_defaults_point_at_local_temporal() -> None:
    settings = WorkerSettings(_env_file=None)

    assert settings.temporal_address == "localhost:7233"
    assert settings.temporal_namespace == "default"
    assert settings.task_queue == "agentflow-executions"


def test_temporal_address_comes_from_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AGENTFLOW_TEMPORAL_ADDRESS", "temporal:7233")

    assert WorkerSettings(_env_file=None).temporal_address == "temporal:7233"
