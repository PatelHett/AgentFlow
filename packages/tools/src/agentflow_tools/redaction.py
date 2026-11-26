"""Credential redaction for everything that is logged or audited.

Thin wrapper over the single shared function (``agentflow_llm.redaction``, ADR-031) with the limits
the tool audit trail has always used: strings cut at 500 characters, lists at 50 items.
"""

from typing import Any

from agentflow_llm import redaction as _shared
from agentflow_llm.redaction import LOG_LIMITS, MESSAGE_BODY_KEYS, REDACTED, SAFE_HEADERS

__all__ = ["MAX_STRING", "REDACTED", "SAFE_HEADERS", "redact", "redact_text"]

MAX_STRING = 500


def redact_text(text: str, *, truncate: bool = True) -> str:
    return _shared.redact_text(text, limits=LOG_LIMITS, truncate=truncate)


def redact(
    value: Any,  # noqa: ANN401
    *,
    known_secrets: tuple[str, ...] = (),
    complete: bool = False,
) -> Any:  # noqa: ANN401
    """A JSON-safe copy of ``value`` with credentials and message bodies removed and long strings
    truncated. ``complete=True`` is for what a person must see in full before approving it.
    Raises ``RedactionError`` if redaction fails (fail closed)."""
    return _shared.redact(
        value,
        known_secrets=known_secrets,
        body_keys=MESSAGE_BODY_KEYS,  # an HTTP request body stays auditable, a mail body does not
        limits=LOG_LIMITS,
        complete=complete,
    )
