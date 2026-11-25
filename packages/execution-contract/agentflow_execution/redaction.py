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
    }
)
_SECRET_PAIRS = frozenset({("api", "key"), ("private", "key"), ("access", "key"), ("auth", "key")})
_BODY_KEYS = frozenset(
    {"body", "email_body", "html_body", "text_body", "raw_email", "snippet", "htmlbody", "textbody"}
)
_WORD = re.compile(r"[A-Z]+(?=[A-Z][a-z])|[A-Z]?[a-z]+|[A-Z]+|\d+")

_TEXT_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._~+/=-]+"), f"Bearer {REDACTED}"),
    (re.compile(r"\beyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]*"), REDACTED),
    (re.compile(r"\bsk-[A-Za-z0-9_-]{8,}"), REDACTED),
    (re.compile(r"(?<=://)[^/\s:@]+:[^/\s@]+(?=@)"), REDACTED),
    (
        re.compile(
            r"(?i)\b((?:access_|refresh_|id_)?token|password|passwd|secret|api_?key"
            r"|client_secret|authorization)=([^&\s]+)"
        ),
        rf"\1={REDACTED}",
    ),
)


def _is_secret_key(key: str) -> bool:
    words = [w.lower() for w in _WORD.findall(key)]
    if any(w in _SECRET_WORDS for w in words):
        return True
    return any(pair in _SECRET_PAIRS for pair in zip(words, words[1:], strict=False))


def _is_body_key(key: str) -> bool:
    return key.lower() in _BODY_KEYS


def redact_text(text: str) -> str:
    for pattern, replacement in _TEXT_PATTERNS:
        text = pattern.sub(replacement, text)
    return text


def redact(value: Any, *, email_bodies: bool = False) -> Any:  # noqa: ANN401
    """A redacted copy of ``value``: dicts, lists and strings are walked, the input is untouched."""
    if isinstance(value, dict):
        return {
            key: (
                REDACTED
                if isinstance(key, str)
                and (_is_secret_key(key) or (email_bodies and _is_body_key(key)))
                else redact(item, email_bodies=email_bodies)
            )
            for key, item in value.items()
        }
    if isinstance(value, list | tuple):
        return [redact(item, email_bodies=email_bodies) for item in value]
    if isinstance(value, str):
        return redact_text(value)
    return value
