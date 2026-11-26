"""Route-level rate limiting (ADR-018): ``Depends(rate_limited("login"))`` on a route.

The dependency runs before authentication and database access, so floods are cut off cheaply.
Every refusal is the same 429 body with only ``Retry-After``: the response never says which limit
fired, how many requests were allowed or what the key was.
"""

import hashlib
from collections.abc import Callable

from fastapi import HTTPException, Request, status

from app.core.config import Settings
from app.core.rate_limit import RateLimiter
from app.schemas.auth import LoginRequest

TOO_MANY = "rate limit exceeded"


def client_address(request: Request, trust_forwarded_for: bool) -> str:
    """The caller's address. ``X-Forwarded-For`` is honoured only behind our own proxy and then
    only its rightmost entry, which the proxy itself appended (earlier ones are client-supplied)."""
    if trust_forwarded_for:
        forwarded = request.headers.get("x-forwarded-for", "")
        if forwarded.strip():
            return forwarded.rsplit(",", 1)[-1].strip()
    return request.client.host if request.client else "unknown"


def _reject(retry_after: int) -> HTTPException:
    return HTTPException(
        status.HTTP_429_TOO_MANY_REQUESTS, TOO_MANY, headers={"Retry-After": str(retry_after)}
    )


def check_limit(request: Request, bucket: str, key: str | None = None) -> None:
    """Count one request against ``bucket`` (for the caller's address, or an explicit key)."""
    settings: Settings = request.app.state.settings
    if not settings.rate_limits_active:
        return
    limiter: RateLimiter = request.app.state.rate_limiter
    limit = settings.rate_limit_for(bucket)
    subject = key if key is not None else client_address(request, settings.trust_forwarded_for)
    retry_after = limiter.hit(
        f"{bucket}:{subject}", limit=limit, window=settings.rate_limit_window_seconds
    )
    if retry_after is not None:
        raise _reject(retry_after)


def rate_limited(bucket: str) -> Callable[[Request], None]:
    def dependency(request: Request) -> None:
        check_limit(request, bucket)

    return dependency


def login_account_limit(request: Request, body: LoginRequest) -> None:
    """Throttle guessing against one account regardless of how many addresses it comes from."""
    scheme, _, rest = body.credential.partition(":")
    identity = f"{scheme}:{rest.partition(':')[0].strip().lower()}"
    digest = hashlib.sha256(identity.encode()).hexdigest()[:32]
    check_limit(request, "login_per_account", key=digest)
