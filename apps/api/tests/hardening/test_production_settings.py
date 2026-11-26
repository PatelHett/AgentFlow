"""The API refuses to start in production with missing or weak secrets or dev defaults."""

from pathlib import Path

import pytest
from pydantic import ValidationError

from app.core.config import Settings, load_settings

STRONG_KEY = "q7Zr2mXv9LkT4bYw1NcHs8DjFgP3aUeR6oIt0VxEyB5"
STRONG_DB = f"postgresql+psycopg://agentflow:{STRONG_KEY}@postgres:5432/agentflow"


def production(**overrides: object) -> Settings:
    values: dict[str, object] = {
        "environment": "production",
        "auth_signing_key": STRONG_KEY,
        "database_url": STRONG_DB,
        "auth_provider": "local",
        "local_users": "ops@example.org:scrypt$x$y",
    }
    values.update(overrides)
    return Settings(_env_file=None, **values)  # type: ignore[arg-type]


def test_a_complete_production_configuration_is_accepted() -> None:
    assert production().environment == "production"


@pytest.mark.parametrize(
    "overrides",
    [
        {"auth_signing_key": None},
        {"auth_signing_key": ""},
        {"auth_signing_key": "too-short"},
        {"auth_signing_key": "dev-signing-key-dev-signing-key-dev-signing-key"},
        {"database_url": None},
        {
            "database_url": "postgresql+psycopg://agentflow:agentflow_dev_only@localhost:5433/agentflow"
        },
        {"auth_provider": "dev"},
        {"local_users": None},
        {"billing_webhook_secret": "weak"},
        {"cors_allowed_origins": "*"},
        {"cors_allowed_origins": "https://ok.example, *"},
    ],
)
def test_production_refuses_missing_weak_or_dev_default_settings(
    overrides: dict[str, object],
) -> None:
    with pytest.raises(ValidationError):
        production(**overrides)


def test_the_error_names_the_problem_but_never_echoes_the_secret() -> None:
    with pytest.raises(ValidationError) as caught:
        production(auth_signing_key="weakweakweakweakweakweakweakweakweak")
    text = str(caught.value)
    assert "AGENTFLOW_AUTH_SIGNING_KEY" in text
    assert "weakweakweak" not in text


def test_development_keeps_working_without_secrets(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AGENTFLOW_ENVIRONMENT", "development")  # no default any more
    settings = Settings(_env_file=None)
    assert settings.environment == "development"
    assert settings.auth_provider == "dev"


def test_secrets_are_read_from_files_in_the_secrets_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "agentflow_auth_signing_key").write_text(STRONG_KEY + "\n")
    (tmp_path / "agentflow_database_url").write_text(STRONG_DB + "\n")
    monkeypatch.chdir(tmp_path)  # a developer's .env must not shadow the secret files
    monkeypatch.setenv("AGENTFLOW_SECRETS_DIR", str(tmp_path))
    monkeypatch.delenv("AGENTFLOW_DATABASE_URL", raising=False)  # env outranks secret files
    monkeypatch.setenv("AGENTFLOW_ENVIRONMENT", "production")
    monkeypatch.setenv("AGENTFLOW_AUTH_PROVIDER", "local")
    (tmp_path / "agentflow_local_users").write_text("ops@example.org:scrypt$x$y\n")

    settings = load_settings()

    assert settings.auth_signing_key is not None
    assert settings.auth_signing_key.get_secret_value() == STRONG_KEY
    assert settings.database_url == STRONG_DB


def test_cors_allow_list_is_parsed_from_a_comma_separated_setting() -> None:
    settings = production(cors_allowed_origins="https://a.example, https://b.example")
    assert settings.cors_origins == ["https://a.example", "https://b.example"]
    assert production().cors_origins == []
