"""Credential redaction for everything that is logged or audited."""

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


def redact_text(text: str) -> str:
    for pattern in _SECRET_IN_TEXT:
        text = pattern.sub(REDACTED, text)
    text = _SECRET_IN_URL.sub(lambda m: m.group(1) + REDACTED, text)
    text = _SECRET_ASSIGNMENT.sub(lambda m: m.group(1) + m.group(2) + REDACTED, text)
    return text if len(text) <= MAX_STRING else text[:MAX_STRING] + "...[truncated]"


def redact(value: Any, *, known_secrets: tuple[str, ...] = (), depth: int = 0) -> Any:  # noqa: ANN401
    """A JSON-safe copy of ``value`` with credentials removed and long strings truncated."""
    if depth > 8:
        return REDACTED
    if isinstance(value, dict):
        return {
            str(key): REDACTED
            if _SENSITIVE_KEY.search(str(key))
            else redact(item, known_secrets=known_secrets, depth=depth + 1)
            for key, item in value.items()
        }
    if isinstance(value, list | tuple | set | frozenset):
        return [redact(item, known_secrets=known_secrets, depth=depth + 1) for item in value][:50]
    if isinstance(value, str):
        for secret in known_secrets:
            if secret:
                value = value.replace(secret, REDACTED)
        return redact_text(value)
    if value is None or isinstance(value, bool | int | float):
        return value
    return redact_text(str(value))
