"""Credential redaction for everything that is logged or audited."""

import json
import re
from typing import Any

REDACTED = "[REDACTED]"
MAX_STRING = 500

_SENSITIVE_KEY = re.compile(
    r"(authorization|cookie|token|secret|password|passwd|api[_-]?key|credential|bearer|signature)",
    re.IGNORECASE,
)
_SECRET_IN_TEXT = [
    re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._~+/=-]{8,}"),
    re.compile(r"(?i)\bBasic\s+[A-Za-z0-9+/=]{8,}"),
    re.compile(r"\bsk-[A-Za-z0-9_-]{8,}"),
    re.compile(r"\bya29\.[A-Za-z0-9._-]{8,}"),
]
_SECRET_IN_URL = re.compile(r"(?i)([?&](?:access_token|token|api_key|key|secret|password)=)[^&\s]+")
# "token=abc", "password: abc", "api_key = abc" anywhere in free text
_SECRET_ASSIGNMENT = re.compile(
    r"(?i)\b((?:access_|refresh_|id_)?token|secret|password|passwd|api[_-]?key)(\s*[=:]\s*)[^\s,;&\"']+"
)


# Header names whose values are harmless. Every other header value is redacted: a key-name blocklist
# misses ``X-Auth``, ``X-Session``, ``X-Amz-Security-Token`` and whatever a provider invents next.
SAFE_HEADERS = frozenset(
    {
        "accept",
        "accept-charset",
        "accept-encoding",
        "accept-language",
        "cache-control",
        "content-type",
        "content-language",
        "if-match",
        "if-none-match",
        "if-modified-since",
        "if-unmodified-since",
        "user-agent",
        "x-request-id",
    }
)


def redact_text(text: str, *, truncate: bool = True) -> str:
    for pattern in _SECRET_IN_TEXT:
        text = pattern.sub(REDACTED, text)
    text = _SECRET_IN_URL.sub(lambda m: m.group(1) + REDACTED, text)
    text = _SECRET_ASSIGNMENT.sub(lambda m: m.group(1) + m.group(2) + REDACTED, text)
    if truncate and len(text) > MAX_STRING:
        return text[:MAX_STRING] + "...[truncated]"
    return text


def _redact_headers(headers: dict[Any, Any]) -> dict[str, Any]:
    return {
        str(name): value
        if str(name).lower() in SAFE_HEADERS and isinstance(value, str)
        else REDACTED
        for name, value in headers.items()
    }


def _redact_string(value: str, complete: bool, depth: int) -> str:
    """Text, or a JSON document held in a string (an HTTP body), with credentials removed."""
    if value.lstrip()[:1] in ("{", "["):
        try:
            parsed = json.loads(value)
        except ValueError:
            parsed = None
        if isinstance(parsed, dict | list):
            redacted = redact(parsed, complete=complete, depth=depth + 1)
            return json.dumps(redacted, ensure_ascii=False)
    return redact_text(value, truncate=not complete)


def redact(
    value: Any,  # noqa: ANN401
    *,
    known_secrets: tuple[str, ...] = (),
    depth: int = 0,
    complete: bool = False,
) -> Any:  # noqa: ANN401
    """A JSON-safe copy of ``value`` with credentials removed and long strings truncated.

    ``complete=True`` is for what a person must see in full before approving it: credentials are
    still removed, but nothing is truncated and no list is cut short.
    """
    if depth > (32 if complete else 8):
        return REDACTED
    if isinstance(value, dict):
        return {
            str(key): REDACTED
            if _SENSITIVE_KEY.search(str(key))
            else _redact_headers(item)
            if str(key).lower() == "headers" and isinstance(item, dict)
            else redact(item, known_secrets=known_secrets, depth=depth + 1, complete=complete)
            for key, item in value.items()
        }
    if isinstance(value, list | tuple | set | frozenset):
        items = [
            redact(item, known_secrets=known_secrets, depth=depth + 1, complete=complete)
            for item in value
        ]
        return items if complete else items[:50]
    if isinstance(value, str):
        for secret in known_secrets:
            if secret:
                value = value.replace(secret, REDACTED)
        return _redact_string(value, complete, depth)
    if value is None or isinstance(value, bool | int | float):
        return value
    return redact_text(str(value), truncate=not complete)
