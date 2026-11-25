"""Access-token signing and opaque-token helpers. Pure functions; no database."""

import datetime as dt
import hashlib
import secrets
import uuid
from dataclasses import dataclass

import jwt

from app.services.errors import AuthenticationError

ALGORITHM = "HS256"
ISSUER = "agentflow-api"
MIN_KEY_LENGTH = 32


def new_opaque_token() -> str:
    """A 256-bit random URL-safe token (refresh tokens, invitation tokens)."""
    return secrets.token_urlsafe(32)


def hash_token(token: str) -> str:
    """SHA-256 hex digest. Tokens are high-entropy, so a fast hash is appropriate."""
    return hashlib.sha256(token.encode()).hexdigest()


@dataclass(frozen=True)
class AccessClaims:
    user_id: uuid.UUID
    session_id: uuid.UUID
    expires_at: dt.datetime


class AccessTokenSigner:
    """Issues and verifies short-lived HS256 access tokens bound to a server-side session."""

    def __init__(self, signing_key: str) -> None:
        if len(signing_key) < MIN_KEY_LENGTH:
            raise ValueError(f"signing key must be at least {MIN_KEY_LENGTH} characters")
        self._key = signing_key

    def issue(
        self,
        *,
        user_id: uuid.UUID,
        session_id: uuid.UUID,
        issued_at: dt.datetime,
        expires_at: dt.datetime,
    ) -> str:
        payload = {
            "iss": ISSUER,
            "sub": str(user_id),
            "sid": str(session_id),
            "iat": int(issued_at.timestamp()),
            "exp": int(expires_at.timestamp()),
        }
        return jwt.encode(payload, self._key, algorithm=ALGORITHM)

    def verify(self, token: str, *, now: dt.datetime) -> AccessClaims:
        # Expiry is checked against the injected clock rather than the wall clock.
        try:
            claims = jwt.decode(
                token,
                self._key,
                algorithms=[ALGORITHM],
                issuer=ISSUER,
                options={
                    "require": ["sub", "sid", "exp", "iat"],
                    "verify_exp": False,
                    "verify_iat": False,
                },
            )
            expires_at = dt.datetime.fromtimestamp(int(claims["exp"]), tz=dt.UTC)
            user_id = uuid.UUID(claims["sub"])
            session_id = uuid.UUID(claims["sid"])
        except (jwt.InvalidTokenError, ValueError, TypeError) as exc:
            raise AuthenticationError("invalid access token") from exc
        if expires_at <= now:
            raise AuthenticationError("access token expired")
        return AccessClaims(user_id=user_id, session_id=session_id, expires_at=expires_at)
