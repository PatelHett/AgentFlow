"""Signing, verification and payload rules of incoming webhooks (ADR-028). Pure functions.

Scheme: ``X-AgentFlow-Signature: v1=<hex>`` where ``<hex>`` is the lowercase hexadecimal
HMAC-SHA256, keyed with the exact secret string (UTF-8), of ``<timestamp>.<raw body>``, and
``X-AgentFlow-Timestamp`` is the Unix time in whole seconds.

Verification never short-circuits: the timestamp window, the header shapes and the MAC of every
secret are all evaluated, with ``hmac.compare_digest``, before the single boolean outcome is
formed. A caller (or an attacker timing the endpoint) learns only "valid" or "not valid".
"""

import hashlib
import hmac
import json
import re
import secrets
from collections.abc import Sequence
from typing import Any

TIMESTAMP_TOLERANCE_SECONDS = 300
MAX_BODY_BYTES = 262_144  # 256 KiB
MAX_DEPTH = 32
MAX_KEYS = 10_000
SECRET_PREFIX = "afwh_"  # noqa: S105 - a public prefix, not a secret
SIGNATURE_PREFIX = "v1="
MAX_SIGNATURE_HEADER = 256
MAX_TIMESTAMP_DIGITS = 12

_TIMESTAMP = re.compile(r"[0-9]{1,12}")
_SIGNATURE = re.compile(r"v1=[0-9a-f]{64}")
_IDEMPOTENCY_KEY = re.compile(r"[A-Za-z0-9._:-]{1,128}")
# Used instead of a real key (or a real digest) when an input is missing or malformed, so the
# failing path does the same work as the one for a wrong signature.
_DUMMY_KEY = b"agentflow-webhook-dummy-key-never-a-secret"
_DUMMY_DIGEST = b"0" * 64


def new_public_id() -> str:
    """24 random bytes, base64url without padding: 32 characters."""
    return secrets.token_urlsafe(24)


def new_secret() -> str:
    """``afwh_`` plus 32 random bytes as base64url without padding (43 characters)."""
    return SECRET_PREFIX + secrets.token_urlsafe(32)


def compute_signature(secret: str, timestamp: str, body: bytes) -> str:
    """The ``X-AgentFlow-Signature`` value for a request (used by tests, the helper and docs)."""
    mac = hmac.new(secret.encode(), f"{timestamp}.".encode() + body, hashlib.sha256)
    return SIGNATURE_PREFIX + mac.hexdigest()


def verify_signature(
    secrets_in_force: Sequence[str],
    *,
    timestamp_header: str | None,
    signature_header: str | None,
    body: bytes,
    now: float,
) -> bool:
    """True only if the timestamp is fresh, the signature well formed and it matches a secret.

    ``secrets_in_force`` is the current secret followed by the previous one while its overlap
    window lasts. Exactly two comparisons always run, whether or not a previous secret exists.
    """
    timestamp_ok = (
        timestamp_header is not None
        and len(timestamp_header) <= MAX_TIMESTAMP_DIGITS
        and _TIMESTAMP.fullmatch(timestamp_header) is not None
    )
    fresh = timestamp_ok and abs(now - int(timestamp_header or "0")) <= TIMESTAMP_TOLERANCE_SECONDS
    signature_ok = (
        signature_header is not None
        and len(signature_header) <= MAX_SIGNATURE_HEADER
        and _SIGNATURE.fullmatch(signature_header) is not None
    )
    supplied = (
        signature_header[len(SIGNATURE_PREFIX) :].encode()
        if signature_ok and signature_header
        else _DUMMY_DIGEST
    )
    signed_timestamp = timestamp_header if timestamp_ok and timestamp_header else "0"

    slots: list[tuple[bytes, bool]] = [(s.encode(), True) for s in secrets_in_force[:2]]
    while len(slots) < 2:
        slots.append((_DUMMY_KEY, False))
    matched = False
    for key, real in slots:
        expected = (
            hmac.new(key, f"{signed_timestamp}.".encode() + body, hashlib.sha256)
            .hexdigest()
            .encode()
        )
        equal = hmac.compare_digest(expected, supplied)  # equal-length byte strings
        matched = matched or (equal and real)
    return bool(matched & fresh & signature_ok)


def valid_idempotency_key(value: str) -> bool:
    return _IDEMPOTENCY_KEY.fullmatch(value) is not None


def sha256_hex(*parts: bytes) -> str:
    digest = hashlib.sha256()
    for part in parts:
        digest.update(part)
    return digest.hexdigest()


class InvalidPayloadError(ValueError):
    """The body is not an acceptable payload. The message is a fixed phrase, never user data."""


def _no_duplicates(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise InvalidPayloadError("duplicate key")
        result[key] = value
    return result


def _reject_constant(_: str) -> Any:  # noqa: ANN401
    raise InvalidPayloadError("not a JSON number")  # NaN and Infinity are not JSON


def parse_payload(raw: bytes) -> dict[str, Any]:
    """The JSON object in ``raw``, or InvalidPayloadError.

    Rules: UTF-8 JSON, a top-level object, no duplicate keys, nesting depth at most 32, at most
    10,000 keys in total, and no NUL characters (Postgres cannot store them in JSON).
    """
    try:
        value = json.loads(
            raw.decode("utf-8"), object_pairs_hook=_no_duplicates, parse_constant=_reject_constant
        )
    except (UnicodeDecodeError, ValueError, RecursionError) as exc:
        raise InvalidPayloadError("not valid JSON") from exc
    if not isinstance(value, dict):
        raise InvalidPayloadError("the top-level value must be an object")
    _check_shape(value)
    return value


def _check_shape(root: dict[str, Any]) -> None:
    keys = 0
    stack: list[tuple[Any, int]] = [(root, 1)]  # iterative: a deep body cannot exhaust the stack
    while stack:
        node, depth = stack.pop()
        if depth > MAX_DEPTH:
            raise InvalidPayloadError("nested too deeply")
        if isinstance(node, dict):
            keys += len(node)
            if keys > MAX_KEYS:
                raise InvalidPayloadError("too many keys")
            for key, child in node.items():
                if "\x00" in key:
                    raise InvalidPayloadError("NUL character")
                stack.append((child, depth + 1))
        elif isinstance(node, list):
            stack.extend((child, depth + 1) for child in node)
        elif isinstance(node, str) and "\x00" in node:
            raise InvalidPayloadError("NUL character")
