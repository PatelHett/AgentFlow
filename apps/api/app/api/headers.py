"""Response headers for endpoints that carry secrets (tokens, OAuth codes and state)."""

from fastapi import Response


def no_store(response: Response) -> None:
    """Dependency: such responses must not be cached or leaked through the Referer header."""
    response.headers["Cache-Control"] = "no-store"
    response.headers["Referrer-Policy"] = "no-referrer"
