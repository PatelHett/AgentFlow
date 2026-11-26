"""The dev auth provider (accepts `dev:<email>`, no verification) must fail CLOSED at startup."""

import pytest
from fastapi.testclient import TestClient

from app.api.dependencies import get_settings
from app.core.config import Settings
from app.main import create_app


def start(monkeypatch: pytest.MonkeyPatch, environment: str | None) -> None:
    monkeypatch.delenv("AGENTFLOW_ENVIRONMENT", raising=False)
    kwargs = {} if environment is None else {"environment": environment}
    settings = Settings(_env_file=None, **kwargs)  # type: ignore[arg-type]
    app = create_app()
    app.dependency_overrides[get_settings] = lambda: settings
    with TestClient(app):
        pass


@pytest.mark.parametrize("environment", [None, "production"])
def test_the_api_refuses_to_start_with_the_dev_provider_outside_dev_and_test(
    monkeypatch: pytest.MonkeyPatch, environment: str | None
) -> None:
    # Unset: the startup check refuses. Production: the ADR-018 settings validation refuses
    # earlier still (a ValueError), so either way the process never serves.
    with pytest.raises((RuntimeError, ValueError), match="AGENTFLOW_ENVIRONMENT|production"):
        start(monkeypatch, environment)


@pytest.mark.parametrize("environment", ["development", "test"])
def test_the_api_starts_with_the_dev_provider_in_explicit_dev_and_test(
    monkeypatch: pytest.MonkeyPatch, environment: str
) -> None:
    start(monkeypatch, environment)


def test_an_empty_environment_variable_counts_as_unset(monkeypatch: pytest.MonkeyPatch) -> None:
    # docker compose passes `${AGENTFLOW_ENVIRONMENT:-}` as an empty string when it is not set.
    monkeypatch.setenv("AGENTFLOW_ENVIRONMENT", "")

    assert Settings(_env_file=None).environment is None
