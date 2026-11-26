"""Short-lived tokens that authorize opening one execution's event stream (ADR-016).

Browsers' EventSource cannot set an Authorization header, so a client trades its access token
(POST .../stream-token) for one of these and passes it in the query string. It is bound to one
user, organization and execution, expires after seconds, has a different issuer and audience than
access tokens (so neither can be used as the other), and is single use (its ``jti`` is recorded when
the stream opens, see ``stream_leases``); membership and role are re-checked then.
"""

import datetime as dt
import uuid
from dataclasses import dataclass

import jwt

from app.services.errors import AuthenticationError
from app.services.tokens import ALGORITHM, MIN_KEY_LENGTH

ISSUER = "agentflow-api-stream"
AUDIENCE = "execution-stream"


@dataclass(frozen=True)
class StreamClaims:
    user_id: uuid.UUID
    organization_id: uuid.UUID
    execution_id: uuid.UUID
    expires_at: dt.datetime
    jti: str


class StreamTokenSigner:
    def __init__(self, signing_key: str) -> None:
        if len(signing_key) < MIN_KEY_LENGTH:
            raise ValueError(f"signing key must be at least {MIN_KEY_LENGTH} characters")
        self._key = signing_key

    def issue(
        self,
        *,
        user_id: uuid.UUID,
        organization_id: uuid.UUID,
        execution_id: uuid.UUID,
        expires_at: dt.datetime,
    ) -> str:
        payload = {
            "iss": ISSUER,
            "aud": AUDIENCE,
            "sub": str(user_id),
            "org": str(organization_id),
            "exe": str(execution_id),
            "exp": int(expires_at.timestamp()),
            "jti": uuid.uuid4().hex,  # single use: recorded when the stream opens
        }
        return jwt.encode(payload, self._key, algorithm=ALGORITHM)

    def verify(self, token: str, *, now: dt.datetime) -> StreamClaims:
        try:
            claims = jwt.decode(
                token,
                self._key,
                algorithms=[ALGORITHM],
                issuer=ISSUER,
                audience=AUDIENCE,
                options={"require": ["sub", "org", "exe", "exp", "jti"], "verify_exp": False},
            )
            expires_at = dt.datetime.fromtimestamp(int(claims["exp"]), tz=dt.UTC)
            parsed = StreamClaims(
                user_id=uuid.UUID(claims["sub"]),
                organization_id=uuid.UUID(claims["org"]),
                execution_id=uuid.UUID(claims["exe"]),
                expires_at=expires_at,
                jti=str(claims["jti"])[:64],
            )
        except (jwt.InvalidTokenError, ValueError, TypeError) as exc:
            raise AuthenticationError("invalid stream token") from exc
        if expires_at <= now:  # checked against the injected clock, like access tokens
            raise AuthenticationError("stream token expired")
        return parsed
