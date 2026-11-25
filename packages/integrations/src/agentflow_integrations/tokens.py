import datetime as dt
from dataclasses import dataclass, field

EXPIRY_MARGIN = dt.timedelta(seconds=60)


@dataclass(frozen=True)
class TokenSet:
    """OAuth tokens for one connected account. Treat as a secret: repr hides the values."""

    access_token: str = field(repr=False)
    refresh_token: str | None = field(repr=False)
    expires_at: dt.datetime
    scopes: tuple[str, ...] = ()

    def is_expired(self, now: dt.datetime) -> bool:
        """True when the access token is expired or within the safety margin of expiring."""
        return now + EXPIRY_MARGIN >= self.expires_at

    def __str__(self) -> str:
        return f"TokenSet(expires_at={self.expires_at.isoformat()}, scopes={list(self.scopes)})"
