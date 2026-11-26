"""Keep secrets that travel in URLs (OAuth `code`/`state`, stream tokens, ...) out of access logs.

uvicorn's access logger formats the full request path including the query string. A filter on
that logger replaces the value of every sensitive query parameter before any handler sees it.
"""

import logging
from urllib.parse import unquote_plus

REDACTED = "REDACTED"
# Exact names, plus anything whose name contains one of the fragments below.
SENSITIVE_NAMES = frozenset({"code", "state", "sig", "key", "jwt", "otp"})
SENSITIVE_FRAGMENTS = ("token", "secret", "password", "passwd", "credential", "signature", "auth")
ACCESS_LOGGER = "uvicorn.access"


def is_sensitive(name: str) -> bool:
    lowered = name.lower()
    return lowered in SENSITIVE_NAMES or any(part in lowered for part in SENSITIVE_FRAGMENTS)


def redact_target(target: str) -> str:
    """The request target with the value of each sensitive query parameter replaced."""
    path, sep, query = target.partition("?")
    if not sep:
        return target
    fragment = ""
    if "#" in query:
        query, _, fragment = query.partition("#")
    parts = []
    for item in query.split("&"):
        name, eq, _value = item.partition("=")
        # decode only to classify the name; harmless items keep their original spelling
        parts.append(f"{name}={REDACTED}" if eq and is_sensitive(unquote_plus(name)) else item)
    return f"{path}?{'&'.join(parts)}" + (f"#{fragment}" if fragment else "")


class RedactQueryFilter(logging.Filter):
    """Rewrites uvicorn access-log records: args are (client, method, path, version, status)."""

    def filter(self, record: logging.LogRecord) -> bool:
        args = record.args
        if isinstance(args, tuple) and len(args) >= 3 and isinstance(args[2], str):
            record.args = (*args[:2], redact_target(args[2]), *args[3:])
        elif isinstance(record.msg, str) and "?" in record.msg:
            record.msg = _redact_words(record.msg)
        return True


def _redact_words(message: str) -> str:
    return " ".join(redact_target(word) if "?" in word else word for word in message.split(" "))


def install_access_log_redaction() -> None:
    """Idempotent: attach the filter to uvicorn's access logger."""
    logger = logging.getLogger(ACCESS_LOGGER)
    if not any(isinstance(f, RedactQueryFilter) for f in logger.filters):
        logger.addFilter(RedactQueryFilter())
