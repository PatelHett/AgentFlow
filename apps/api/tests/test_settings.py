import pytest
from pydantic import ValidationError

from app.core.config import Settings


def test_defaults_are_development_and_info_logging() -> None:
    settings = Settings(_env_file=None)

    assert settings.environment == "development"
    assert settings.log_level == "INFO"


def test_values_are_read_from_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AGENTFLOW_ENVIRONMENT", "production")
    monkeypatch.setenv("AGENTFLOW_LOG_LEVEL", "WARNING")

    settings = Settings(_env_file=None)

    assert settings.environment == "production"
    assert settings.log_level == "WARNING"


def test_invalid_environment_fails_fast(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AGENTFLOW_ENVIRONMENT", "staging-ish")

    with pytest.raises(ValidationError):
        Settings(_env_file=None)


def test_health_endpoint_reports_configured_service_version(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from fastapi.testclient import TestClient

    from app.api.dependencies import get_settings
    from app.main import create_app

    get_settings.cache_clear()
    monkeypatch.setenv("AGENTFLOW_SERVICE_VERSION", "9.9.9")
    try:
        body = TestClient(create_app()).get("/health").json()
    finally:
        get_settings.cache_clear()

    assert body["version"] == "9.9.9"
