"""The worker also refuses to start in production with a weak database password (ADR-018)."""

from pathlib import Path

import pytest
from pydantic import ValidationError

from worker.config import WorkerSettings, load_worker_settings

STRONG = "q7Zr2mXv9LkT4bYw1NcHs8DjFgP3aUeR6oIt0VxEyB5"


def test_production_with_a_strong_database_password_is_accepted() -> None:
    url = f"postgresql+psycopg://agentflow:{STRONG}@postgres:5432/agentflow"
    assert WorkerSettings(_env_file=None, environment="production", database_url=url)


@pytest.mark.parametrize(
    "url",
    [
        None,
        "postgresql+psycopg://agentflow:agentflow_dev_only@postgres:5432/agentflow",
        "postgresql+psycopg://agentflow@postgres:5432/agentflow",
    ],
)
def test_production_refuses_missing_or_dev_database_credentials(url: str | None) -> None:
    with pytest.raises(ValidationError) as caught:
        WorkerSettings(_env_file=None, environment="production", database_url=url)
    assert "agentflow_dev_only" not in str(caught.value)


def test_development_is_unchanged() -> None:
    assert WorkerSettings(_env_file=None).environment == "development"


def test_the_database_url_can_come_from_a_secret_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    url = f"postgresql+psycopg://agentflow:{STRONG}@postgres:5432/agentflow"
    (tmp_path / "agentflow_database_url").write_text(url + "\n")
    monkeypatch.chdir(tmp_path)  # a developer's .env must not shadow the secret files
    monkeypatch.setenv("AGENTFLOW_SECRETS_DIR", str(tmp_path))
    monkeypatch.delenv("AGENTFLOW_DATABASE_URL", raising=False)  # env outranks secret files
    monkeypatch.setenv("AGENTFLOW_ENVIRONMENT", "production")

    assert load_worker_settings().database_url == url
