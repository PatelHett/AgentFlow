"""Response headers for endpoints that carry secrets (tokens, OAuth codes and state)."""

import re
from collections.abc import Awaitable, Callable

from fastapi import Request, Response

# Token-bearing responses (login, refresh), the OAuth callback (code and state in the URL) and the
# start of a connect (authorization URL with the state). Error responses are covered too.
_SECRET_PATHS = re.compile(
    r"^(/auth/(login|refresh)|/integrations/[^/]+/callback"
    r"|/organizations/[^/]+/integrations/[^/]+/connect"
    r"|/organizations/[^/]+/invitations)$"
)


async def no_store_middleware(
    request: Request, call_next: Callable[[Request], Awaitable[Response]]
) -> Response:
    """Such responses must not be cached or leaked through the Referer header."""
    response = await call_next(request)
    if _SECRET_PATHS.match(request.url.path):
        response.headers["Cache-Control"] = "no-store"
        response.headers["Referrer-Policy"] = "no-referrer"
    return response
