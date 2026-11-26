"""Central redaction (ADR-016): secrets never reach structured logs, error details or responses.

Thin wrapper over the single shared function (``agentflow_llm.redaction``, ADR-031) with the wide
limits structured logs use. ``email_bodies=True`` additionally drops message bodies, which must
never be logged (ADR-013); it is used for logs and events, not for API payloads a user owns.
Redaction fails closed: it raises ``RedactionError`` and the caller drops the record.
"""

from typing import Any

from agentflow_llm import redaction as _shared
from agentflow_llm.redaction import REDACTED, WIDE_LIMITS

__all__ = [
    "MAX_DEPTH",
    "MAX_ITEMS",
    "MAX_TEXT_CHARS",
    "REDACTED",
    "TRUNCATED",
    "redact",
    "redact_text",
]

# Limits, all fail closed: nesting deeper than this, strings longer than this and containers with
# more items than this are replaced or truncated, never passed through unexamined.
MAX_DEPTH = WIDE_LIMITS.max_depth
MAX_TEXT_CHARS = WIDE_LIMITS.max_string or 0
MAX_ITEMS = WIDE_LIMITS.max_items or 0
TRUNCATED = WIDE_LIMITS.string_marker


def redact_text(text: str) -> str:
    return _shared.redact_text(text, limits=WIDE_LIMITS)


def redact(value: Any, *, email_bodies: bool = False) -> Any:  # noqa: ANN401
    """A redacted copy of ``value``: containers and strings are walked, the input is untouched."""
    return _shared.redact(value, email_bodies=email_bodies, limits=WIDE_LIMITS)
