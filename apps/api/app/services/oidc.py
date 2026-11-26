"""Pluggable identity-provider interface.

Login verifies an opaque credential (for a real OIDC provider: the ID token) and returns the
verified identity. Swapping in Auth0/Keycloak/Entra means adding another `OidcProvider`
implementation and a value for `AGENTFLOW_AUTH_PROVIDER`; sessions, tokens and RBAC are unchanged.
"""

from dataclasses import dataclass
from typing import Protocol

from app.core.config import Settings
from app.services.errors import AuthenticationError, AuthProviderUnavailableError
from app.services.passwords import hash_password, verify_password


@dataclass(frozen=True)
class OidcIdentity:
    subject: str
    email: str
    display_name: str


class OidcProvider(Protocol):
    def verify(self, credential: str) -> OidcIdentity:
        """Return the identity proven by the credential or raise AuthenticationError."""
        ...


class DevOidcProvider:
    """Local/test provider: the credential is `dev:<email>[:<display name>]`.

    It performs NO verification, so anyone can log in as anyone. It is refused unless the
    environment is explicitly development or test.
    """

    def verify(self, credential: str) -> OidcIdentity:
        prefix, _, rest = credential.partition(":")
        email, _, name = rest.partition(":")
        if prefix != "dev" or "@" not in email or len(email) > 320:
            raise AuthenticationError("invalid credential")
        email = email.strip().lower()
        return OidcIdentity(subject=email, email=email, display_name=name.strip() or email)


class LocalOidcProvider:
    """Operator-provisioned users: credential ``local:<email>:<password>`` checked against scrypt
    hashes (one ``email:hash`` per line, ``#`` comments). The production-capable provider until a
    real OIDC provider is wired in; it does no self-registration and has no password reset.
    """

    _DUMMY_HASH = hash_password("unused-timing-equalizer")

    def __init__(self, users: str) -> None:
        self._hashes: dict[str, str] = {}
        for line in users.splitlines():
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            email, _, stored = line.partition(":")
            self._hashes[email.strip().lower()] = stored.strip()

    def verify(self, credential: str) -> OidcIdentity:
        prefix, _, rest = credential.partition(":")
        email, _, password = rest.partition(":")
        email = email.strip().lower()
        stored = self._hashes.get(email)
        # Always run one scrypt so an unknown user costs the same as a wrong password.
        valid = verify_password(password, stored or self._DUMMY_HASH)
        if prefix != "local" or stored is None or not password or not valid:
            raise AuthenticationError("invalid credential")
        return OidcIdentity(subject=email, email=email, display_name=email)


DEV_PROVIDER_ENVIRONMENTS = ("development", "test")


def ensure_provider_allowed(settings: Settings) -> None:
    """Fail closed: the dev provider is only allowed when the environment is EXPLICITLY dev/test.

    An unset environment is not development: a deployment that forgot AGENTFLOW_ENVIRONMENT must
    not let anyone log in as anyone. Called at startup and again when the provider is built.
    """
    if settings.auth_provider == "dev" and settings.environment not in DEV_PROVIDER_ENVIRONMENTS:
        raise AuthProviderUnavailableError(
            "the dev auth provider (no verification) is only allowed when AGENTFLOW_ENVIRONMENT "
            f"is 'development' or 'test' (got {settings.environment!r}); set "
            "AGENTFLOW_ENVIRONMENT explicitly and configure a real auth provider for production"
        )


def build_provider(settings: Settings) -> OidcProvider:
    ensure_provider_allowed(settings)
    if settings.auth_provider == "dev":
        return DevOidcProvider()
    if settings.auth_provider == "local":
        users = settings.local_users.get_secret_value() if settings.local_users else ""
        return LocalOidcProvider(users)
    raise AuthProviderUnavailableError(f"unknown auth provider {settings.auth_provider!r}")
