"""Production secret checks shared by the API and the worker (ADR-018)."""

import pytest

from agentflow_execution.hardening import weak_database_url_reason, weak_secret_reason

STRONG = "q7Zr2mXv9LkT4bYw1NcHs8DjFgP3aUeR6oIt0VxEyB5"


def test_a_long_random_secret_is_accepted() -> None:
    assert weak_secret_reason(STRONG) is None


@pytest.mark.parametrize(
    "value",
    [
        "",
        "short",
        "a" * 40,
        "changeme-changeme-changeme-changeme-123",
        "agentflow_dev_only_agentflow_dev_only_x",
        "1234567890123456789012345678901234567890",
    ],
)
def test_weak_secrets_are_rejected(value: str) -> None:
    assert weak_secret_reason(value) is not None


def test_database_url_with_a_strong_password_is_accepted() -> None:
    url = f"postgresql+psycopg://agentflow:{STRONG}@postgres:5432/agentflow"
    assert weak_database_url_reason(url) is None


@pytest.mark.parametrize(
    "url",
    [
        "postgresql+psycopg://agentflow:agentflow_dev_only@postgres:5432/agentflow",
        "postgresql+psycopg://agentflow@postgres:5432/agentflow",
        "postgresql+psycopg://agentflow:postgres@postgres:5432/agentflow",
        "postgresql+psycopg://agentflow:short@postgres:5432/agentflow",
    ],
)
def test_dev_default_or_missing_database_passwords_are_rejected(url: str) -> None:
    assert weak_database_url_reason(url) is not None
