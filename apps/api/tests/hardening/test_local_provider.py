"""The production-capable "local" provider: operator-provisioned users with scrypt hashes."""

import pytest
from pydantic import SecretStr

from app.core.config import Settings
from app.services.errors import AuthenticationError
from app.services.oidc import DevOidcProvider, LocalOidcProvider, build_provider
from app.services.passwords import hash_password, verify_password

PASSWORD = "correct horse battery staple"  # noqa: S105


def users_file() -> str:
    return (
        f"# comment\nOps@Example.org:{hash_password(PASSWORD)}\n"
        f"other@example.org:{hash_password('another password 123')}\n"
    )


def test_hashes_are_salted_and_verify_only_the_right_password() -> None:
    first, second = hash_password(PASSWORD), hash_password(PASSWORD)
    assert first != second
    assert verify_password(PASSWORD, first)
    assert not verify_password(PASSWORD + "x", first)
    assert not verify_password(PASSWORD, "not-a-hash")


def test_a_listed_user_logs_in_with_the_right_password() -> None:
    identity = LocalOidcProvider(users_file()).verify(f"local:ops@example.org:{PASSWORD}")
    assert identity.email == "ops@example.org"


def test_passwords_may_contain_colons() -> None:
    provider = LocalOidcProvider(f"a@example.org:{hash_password('pa:ss:word-123456')}")
    assert provider.verify("local:a@example.org:pa:ss:word-123456").email == "a@example.org"


@pytest.mark.parametrize(
    "credential",
    [
        "local:ops@example.org:wrong password",
        "local:nobody@example.org:" + PASSWORD,
        "local:ops@example.org:",
        "local:ops@example.org",
        "dev:ops@example.org",
        "garbage",
    ],
)
def test_everything_else_is_rejected_with_the_same_error(credential: str) -> None:
    with pytest.raises(AuthenticationError) as caught:
        LocalOidcProvider(users_file()).verify(credential)
    assert str(caught.value) == "invalid credential"


def test_build_provider_never_returns_the_dev_provider_in_production() -> None:
    settings = Settings(_env_file=None, environment="test", auth_provider="local")
    assert isinstance(build_provider(settings), LocalOidcProvider) is True
    dev = Settings(_env_file=None, environment="test")
    assert isinstance(build_provider(dev), DevOidcProvider)
    prod_like = Settings(_env_file=None, environment="test", auth_provider="local")
    prod_like.__dict__["environment"] = "production"  # bypass startup validation on purpose
    prod_like.__dict__["auth_provider"] = "dev"
    with pytest.raises(RuntimeError):
        build_provider(prod_like)


def test_local_provider_reads_users_from_settings() -> None:
    settings = Settings(
        _env_file=None,
        environment="test",
        auth_provider="local",
        local_users=SecretStr(users_file()),
    )
    provider = build_provider(settings)
    assert provider.verify(f"local:ops@example.org:{PASSWORD}").email == "ops@example.org"
