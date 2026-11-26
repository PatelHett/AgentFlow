"""The single redaction function (ADR-031, ADR-016): the union of the former tool-registry and
execution-contract rule sets.

Pure, no I/O. Rules, all applied together:

* values under secret-like keys (``password``, ``accessToken``, ``X-Amz-Signature``, ``jwt`` ...)
  are replaced wholesale, and so are message-body keys unless ``email_bodies=False``;
* header values are redacted unless the header name is on a short safe list;
* secret-looking substrings of free text (bearer and basic credentials, JWTs, ``sk-`` and ``ya29.``
  tokens, URL credentials, secret query parameters, ``name=value`` assignments) are masked, and a
  JSON document held in a string is redacted by key;
* known secret values passed by the caller are replaced wherever they appear;
* depth, string length and item counts are limited (``Limits``); what is cut is never inspected or
  returned, so it cannot leak.

It FAILS CLOSED: any internal failure raises ``RedactionError`` and the caller must drop the record
and fail the call. Redaction is heuristic (key names and patterns): a secret in an unusual format
can still pass.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any

from agentflow_llm.untrusted import RedactionError

REDACTED = "[REDACTED]"


@dataclass(frozen=True)
class Limits:
    max_depth: int
    max_string: int | None
    max_items: int | None
    string_marker: str
    item_marker: str | None = None


LOG_LIMITS = Limits(8, 500, 50, "...[truncated]")  # tool audit records and error details
WIDE_LIMITS = Limits(16, 65_536, 10_000, "[TRUNCATED]", "[TRUNCATED]")  # structured logs, events
COMPLETE_LIMITS = Limits(32, None, None, "")  # what a person must see in full before approving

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
# Compact forms (``accesstoken``, ``xapikey``): a key whose letters, separators removed, END with
# one of these, or contain one of the long unambiguous ones, is secret. ``tokens_used`` is not.
_COMPACT_SUFFIXES = ("token", "jwt", "pwd", "apikey")
_COMPACT_CONTAINS = (
    "password",
    "passwd",
    "secret",
    "authorization",
    "credential",
    "bearer",
    "signature",
    "cookie",
    "apikey",
    "sessionid",
)
BODY_KEYS = frozenset(
    {
        "body",
        "body_text",
        "email_body",
        "html_body",
        "text_body",
        "raw_email",
        "snippet",
        "htmlbody",
        "textbody",
    }
)
# Without the generic "body": an HTTP request body is not a message body.
MESSAGE_BODY_KEYS = BODY_KEYS - {"body"}
_WORD = re.compile(r"[A-Z]+(?=[A-Z][a-z])|[A-Z]?[a-z]+|[A-Z]+|\d+")
_NON_ALNUM = re.compile(r"[^a-z0-9]")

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
_TEXT_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._~+/=-]+"), f"Bearer {REDACTED}"),
    (re.compile(r"(?i)(authorization\s*[:=]\s*)basic\s+\S+"), rf"\1Basic {REDACTED}"),
    (
        re.compile(r"\bBasic\s+(?=[A-Za-z0-9+/]*[0-9=+/])[A-Za-z0-9+/]{8,}={0,2}"),
        f"Basic {REDACTED}",
    ),
    # base64 with mixed case and no digit (the case above needs one); plain words do not match
    (re.compile(r"\bBasic\s+(?=[a-z0-9+/]+[A-Z])[A-Za-z0-9+/]{8,}={0,2}"), f"Basic {REDACTED}"),
    (re.compile(r"\beyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]*"), REDACTED),
    (re.compile(r"\bsk-[A-Za-z0-9_-]{8,}"), REDACTED),
    (re.compile(r"\bya29\.[A-Za-z0-9._-]{8,}"), REDACTED),
    (re.compile(r"(?<=://)[^/\s:@]+:[^/\s@]+(?=@)"), REDACTED),
    (
        re.compile(
            rf"(?i)(?<![A-Za-z0-9])((?:{_SECRET_NAMES})[\"']?\s*[:=]\s*)"
            r"(\"[^\"]*\"|'[^']*'|[^\s&,;\"'}]+)"
        ),
        rf"\1{REDACTED}",
    ),
    (
        re.compile(r"(?i)([?&](?:access_token|token|api_key|key|secret|password)=)[^&\s]+"),
        rf"\1{REDACTED}",
    ),
    (re.compile(r"(?i)(?<![A-Za-z0-9_-])((?:key|sig)=)[^&\s]+"), rf"\1{REDACTED}"),
)


def is_secret_key(key: str) -> bool:
    words = [w.lower() for w in _WORD.findall(key)]
    if words == ["key"] or any(w in _SECRET_WORDS for w in words):
        return True
    if any(pair in _SECRET_PAIRS for pair in zip(words, words[1:], strict=False)):
        return True
    compact = _NON_ALNUM.sub("", key.lower())
    return compact.endswith(_COMPACT_SUFFIXES) or any(c in compact for c in _COMPACT_CONTAINS)


def _mask(text: str) -> str:
    for pattern, replacement in _TEXT_PATTERNS:
        text = pattern.sub(replacement, text)
    return text


def redact_text(text: str, *, limits: Limits = LOG_LIMITS, truncate: bool = True) -> str:
    """Free text with secrets masked. The cut-off tail is never inspected or returned."""
    try:
        if truncate and limits.max_string is not None and len(text) > limits.max_string:
            return _mask(text[: limits.max_string]) + limits.string_marker
        return _mask(text)
    except Exception as exc:  # fail closed
        raise RedactionError("redaction failed") from exc


def redact(
    value: Any,  # noqa: ANN401
    *,
    known_secrets: tuple[str, ...] = (),
    email_bodies: bool = True,
    body_keys: frozenset[str] = BODY_KEYS,
    limits: Limits = LOG_LIMITS,
    complete: bool = False,
) -> Any:  # noqa: ANN401
    """A redacted, JSON-safe copy of ``value``; the input is untouched.

    ``complete=True`` is for what a person must see in full before approving it: credentials are
    still removed but nothing is truncated and message bodies are kept.
    Raises ``RedactionError`` if anything goes wrong (fail closed)."""
    active = COMPLETE_LIMITS if complete else limits
    drop: frozenset[str] = frozenset() if complete or not email_bodies else body_keys
    try:
        return _walk(value, known_secrets, drop, active, 0)
    except RedactionError:
        raise
    except Exception as exc:
        raise RedactionError("redaction failed") from exc


def _headers(headers: dict[Any, Any]) -> dict[str, Any]:
    return {
        str(name): value
        if str(name).lower() in SAFE_HEADERS and isinstance(value, str)
        else REDACTED
        for name, value in headers.items()
    }


def _string(
    value: str, known: tuple[str, ...], drop: frozenset[str], limits: Limits, d: int
) -> str:
    for secret in known:
        if secret:
            value = value.replace(secret, REDACTED)
    if value.lstrip()[:1] in ("{", "["):
        try:
            parsed = json.loads(value)
        except ValueError:
            parsed = None
        if isinstance(parsed, dict | list):
            return json.dumps(_walk(parsed, known, drop, limits, d + 1), ensure_ascii=False)
    return redact_text(value, limits=limits, truncate=limits.max_string is not None)


def _walk(value: Any, known: tuple[str, ...], drop: frozenset[str], limits: Limits, d: int) -> Any:  # noqa: ANN401
    if isinstance(value, bytes | bytearray | memoryview):
        return REDACTED
    if isinstance(value, str):
        return _string(value, known, drop, limits, d)
    if value is None or isinstance(value, bool | int | float):
        return value
    if not isinstance(value, dict | list | tuple | set | frozenset):
        return redact_text(str(value), limits=limits, truncate=limits.max_string is not None)
    if d >= limits.max_depth:
        return REDACTED
    if isinstance(value, dict):
        out: dict[Any, Any] = {}
        for index, (key, item) in enumerate(value.items()):
            if limits.max_items is not None and index >= limits.max_items:
                if limits.item_marker:
                    out[limits.item_marker] = True
                break
            name = str(key)
            if is_secret_key(name) or name.lower() in drop:
                out[name] = REDACTED
            elif name.lower() == "headers" and isinstance(item, dict):
                out[name] = _headers(item)
            else:
                out[name] = _walk(item, known, drop, limits, d + 1)
        return out
    items = value if isinstance(value, list | tuple) else list(value)
    cut = items if limits.max_items is None else items[: limits.max_items]
    result = [_walk(item, known, drop, limits, d + 1) for item in cut]
    if limits.item_marker and len(items) > len(cut):
        result.append(limits.item_marker)
    return result
