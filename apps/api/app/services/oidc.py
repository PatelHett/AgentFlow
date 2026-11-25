"""Pluggable identity-provider interface.

Login verifies an opaque credential (for a real OIDC provider: the ID token) and returns the
verified identity. Swapping in Auth0/Keycloak/Entra means adding another `OidcProvider`
implementation and a value for `AGENTFLOW_AUTH_PROVIDER`; sessions, tokens and RBAC are unchanged.
"""

from dataclasses import dataclass
from typing import Protocol

from app.core.config import Settings
from app.services.errors import AuthenticationError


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

    It performs NO verification, so anyone can log in as anyone. It is refused in production.
    """

    def verify(self, credential: str) -> OidcIdentity:
        prefix, _, rest = credential.partition(":")
        email, _, name = rest.partition(":")
        if prefix != "dev" or "@" not in email or len(email) > 320:
            raise AuthenticationError("invalid credential")
        email = email.strip().lower()
        return OidcIdentity(subject=email, email=email, display_name=name.strip() or email)


def build_provider(settings: Settings) -> OidcProvider:
    if settings.auth_provider == "dev":
        if settings.environment == "production":
            raise RuntimeError("the dev auth provider must not be used in production")
        return DevOidcProvider()
    raise RuntimeError(f"unknown auth provider {settings.auth_provider!r}")
