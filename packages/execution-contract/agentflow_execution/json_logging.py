"""Structured JSON logging shared by the API and the worker (ADR-018).

One JSON object per line on stdout (the container log driver ships it). Every line carries the
bound trace id when there is one, structured ``fields`` are redacted by key, and message text and
exception traces are masked for bearer tokens, JWTs, URL credentials and ``key=value`` secrets,
plus any exact secret values the process registers (signing key, database password).
"""

import contextvars
import datetime as dt
import json
import logging
import sys
from collections.abc import Iterable
from typing import IO, Any

from agentflow_execution.redaction import REDACTED, redact, redact_text

_trace_id: contextvars.ContextVar[str | None] = contextvars.ContextVar("trace_id", default=None)
_RESERVED = frozenset(logging.LogRecord("", 0, "", 0, "", None, None).__dict__) | {
    "message",
    "asctime",
    "fields",
}


def bind_trace_id(trace_id: str | None) -> contextvars.Token[str | None]:
    return _trace_id.set(trace_id)


def reset_trace_id(token: contextvars.Token[str | None]) -> None:
    _trace_id.reset(token)


def current_trace_id() -> str | None:
    return _trace_id.get()


class JsonFormatter(logging.Formatter):
    def __init__(self, service: str, secrets: Iterable[str] = ()) -> None:
        super().__init__()
        self._service = service
        # Longest first so a secret that contains another is masked completely.
        self._secrets = sorted({s for s in secrets if len(s) >= 8}, key=len, reverse=True)

    def _mask(self, text: str) -> str:
        for secret in self._secrets:
            text = text.replace(secret, REDACTED)
        return redact_text(text)

    def format(self, record: logging.LogRecord) -> str:
        try:
            message = record.getMessage()
        except (TypeError, ValueError):  # mismatched %-arguments must never break logging
            message = str(record.msg)
        entry: dict[str, Any] = {
            "ts": dt.datetime.fromtimestamp(record.created, dt.UTC).strftime(
                "%Y-%m-%dT%H:%M:%S.%f"
            )[:-3]
            + "Z",
            "level": record.levelname,
            "logger": record.name,
            "service": self._service,
            "message": self._mask(message),
        }
        trace_id = _trace_id.get()
        if trace_id is not None:
            entry["trace_id"] = trace_id
        fields = getattr(record, "fields", None)
        if isinstance(fields, dict):
            safe = redact(fields)
            for key, value in safe.items():
                entry.setdefault(str(key), value)
        if record.exc_info:
            entry["exc"] = self._mask(self.formatException(record.exc_info))
        return json.dumps(entry, default=str)


def configure_logging(
    *,
    service: str,
    level: str = "INFO",
    stream: IO[str] | None = None,
    secrets: Iterable[str] = (),
) -> None:
    """Replace the root handlers with a single JSON handler (idempotent)."""
    handler = logging.StreamHandler(stream or sys.stdout)
    handler.setFormatter(JsonFormatter(service, secrets))
    root = logging.getLogger()
    root.handlers[:] = [handler]
    root.setLevel(level)
    # uvicorn installs its own handlers and access log (which would print query strings, and
    # with them stream tokens and OAuth state): route its records through ours, drop access logs.
    for name in ("uvicorn", "uvicorn.error", "uvicorn.access"):
        logger = logging.getLogger(name)
        logger.handlers.clear()
        logger.propagate = True
    logging.getLogger("uvicorn.access").disabled = True
    # httpx logs every outbound request URL at INFO, query string included (OAuth codes).
    for name in ("httpx", "httpx2", "httpcore"):
        logging.getLogger(name).setLevel(logging.WARNING)
