"""Central redaction (ADR-016): secrets never reach structured logs, error details or responses.

Pure functions, no I/O. Two layers: values under secret-like *keys* are replaced wholesale, and
secret-looking substrings of free text (bearer tokens, JWTs, API keys, URL credentials, secret
query parameters) are masked. ``email_bodies=True`` additionally drops message bodies, which must
never be logged (ADR-013); it is used for logs and events, not for API payloads a user owns.
"""

import re
from typing import Any

REDACTED = "[REDACTED]"

_SECRET_WORDS = frozenset(
    {
        "password",
        "passwd",
        "secret",
        "token",
        "apikey",
        "authorization",
        "credential",
        "credentials",
        "cookie",
        "bearer",
        "signature",
        "pwd",
        "jwt",
        "sessionid",
        "sig",
    }
)
_SECRET_PAIRS = frozenset(
    {
        ("api", "key"),
        ("private", "key"),
        ("access", "key"),
        ("auth", "key"),
        ("session", "id"),
        ("secret", "key"),
    }
)
# Limits, all fail closed: nesting deeper than this, strings longer than this and containers with
# more items than this are replaced or truncated, never passed through unexamined.
MAX_DEPTH = 16
MAX_TEXT_CHARS = 65_536
MAX_ITEMS = 10_000
TRUNCATED = "[TRUNCATED]"
_NAME_PATTERNS = (
    "password",
    "passwd",
    "pwd",
    "secret",
    "token",
    "api[_-]?key",
    "apikey",
    "client[_-]?secret",
    "authorization",
    "signature",
    "x-amz-signature",
    "x-amz-security-token",
    "x-amz-credential",
    "jwt",
    "sessionid",
    "session[_-]?id",
)
_SECRET_NAMES = "|".join(_NAME_PATTERNS)
_BODY_KEYS = frozenset(
    {"body", "email_body", "html_body", "text_body", "raw_email", "snippet", "htmlbody", "textbody"}
)
_WORD = re.compile(r"[A-Z]+(?=[A-Z][a-z])|[A-Z]?[a-z]+|[A-Z]+|\d+")

_TEXT_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._~+/=-]+"), f"Bearer {REDACTED}"),
    (re.compile(r"(?i)(authorization\s*[:=]\s*)basic\s+\S+"), rf"\1Basic {REDACTED}"),
    (
        re.compile(r"\bBasic\s+(?=[A-Za-z0-9+/]*[0-9=+/])[A-Za-z0-9+/]{8,}={0,2}"),
        f"Basic {REDACTED}",
    ),
    (re.compile(r"\beyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]*"), REDACTED),
    (re.compile(r"\bsk-[A-Za-z0-9_-]{8,}"), REDACTED),
    (re.compile(r"(?<=://)[^/\s:@]+:[^/\s@]+(?=@)"), REDACTED),
    # name=value and name: value (also quoted, as in JSON or exception text)
    (
        re.compile(
            rf"(?i)(?<![A-Za-z0-9])((?:{_SECRET_NAMES})[\"']?\s*[:=]\s*)"
            r"(\"[^\"]*\"|'[^']*'|[^\s&,;\"'}]+)"
        ),
        rf"\1{REDACTED}",
    ),
    # bare ``key=`` / ``sig=`` are only secret as query parameters (``key`` alone is too common)
    (re.compile(r"(?i)(?<![A-Za-z0-9_-])((?:key|sig)=)[^&\s]+"), rf"\1{REDACTED}"),
)


def _is_secret_key(key: str) -> bool:
    words = [w.lower() for w in _WORD.findall(key)]
    if words == ["key"]:
        return True
    if any(w in _SECRET_WORDS for w in words):
        return True
    return any(pair in _SECRET_PAIRS for pair in zip(words, words[1:], strict=False))


def _is_body_key(key: str) -> bool:
    return key.lower() in _BODY_KEYS


def redact_text(text: str) -> str:
    if len(text) > MAX_TEXT_CHARS:
        text = text[:MAX_TEXT_CHARS] + TRUNCATED
    for pattern, replacement in _TEXT_PATTERNS:
        text = pattern.sub(replacement, text)
    return text


def redact(value: Any, *, email_bodies: bool = False) -> Any:  # noqa: ANN401
    """A redacted copy of ``value``: containers and strings are walked, the input is untouched.

    Fails closed: bytes are replaced, structures nested deeper than ``MAX_DEPTH`` are replaced and
    oversized strings/containers are truncated (the dropped tail is never inspected or returned).
    """
    return _redact(value, email_bodies, 0)


def _redact(value: Any, email_bodies: bool, depth: int) -> Any:  # noqa: ANN401
    if isinstance(value, bytes | bytearray | memoryview):
        return REDACTED
    if isinstance(value, str):
        return redact_text(value)
    if not isinstance(value, dict | list | tuple | set | frozenset):
        return value
    if depth >= MAX_DEPTH:
        return REDACTED
    if isinstance(value, dict):
        out: dict[Any, Any] = {}
        for index, (key, item) in enumerate(value.items()):
            if index >= MAX_ITEMS:
                out[TRUNCATED] = True
                break
            secret = isinstance(key, str) and (
                _is_secret_key(key) or (email_bodies and _is_body_key(key))
            )
            out[key] = REDACTED if secret else _redact(item, email_bodies, depth + 1)
        return out
    items = list(value) if not isinstance(value, list | tuple) else value
    result = [_redact(item, email_bodies, depth + 1) for item in items[:MAX_ITEMS]]
    if len(items) > MAX_ITEMS:
        result.append(TRUNCATED)
    return result
