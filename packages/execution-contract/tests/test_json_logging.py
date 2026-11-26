"""Structured JSON logs with trace ids and no secrets (ADR-018)."""

import io
import json
import logging
from collections.abc import Iterator

import pytest

from agentflow_execution.json_logging import (
    JsonFormatter,
    bind_trace_id,
    configure_logging,
    reset_trace_id,
)

TRACE = "0123456789abcdef0123456789abcdef"


@pytest.fixture
def lines() -> Iterator[io.StringIO]:
    stream = io.StringIO()
    configure_logging(service="svc", level="DEBUG", stream=stream, secrets=["s3cr3t-value-123456"])
    yield stream
    logging.getLogger().handlers.clear()


def records(stream: io.StringIO) -> list[dict[str, object]]:
    return [json.loads(line) for line in stream.getvalue().splitlines()]


def test_each_line_is_one_json_object_with_the_standard_fields(lines: io.StringIO) -> None:
    logging.getLogger("agentflow.test").info("hello %s", "world")

    (entry,) = records(lines)
    assert entry["message"] == "hello world"
    assert entry["level"] == "INFO"
    assert entry["logger"] == "agentflow.test"
    assert entry["service"] == "svc"
    assert isinstance(entry["ts"], str) and entry["ts"].endswith("Z")
    assert "trace_id" not in entry  # no trace bound


def test_the_bound_trace_id_is_on_every_line_until_reset(lines: io.StringIO) -> None:
    token = bind_trace_id(TRACE)
    logging.getLogger("a").info("inside")
    reset_trace_id(token)
    logging.getLogger("a").info("outside")

    inside, outside = records(lines)
    assert inside["trace_id"] == TRACE
    assert "trace_id" not in outside


def test_structured_fields_are_included_and_redacted_by_key(lines: io.StringIO) -> None:
    logging.getLogger("a").info(
        "step", extra={"fields": {"node_id": "n1", "api_key": "abc", "password": "hunter2"}}
    )

    (entry,) = records(lines)
    assert entry["node_id"] == "n1"
    assert entry["api_key"] == "[REDACTED]"
    assert entry["password"] == "[REDACTED]"


def test_secrets_in_messages_are_masked(lines: io.StringIO) -> None:
    logging.getLogger("a").info(
        "calling with Authorization: Bearer abc.def.ghi and token=xyz and s3cr3t-value-123456 "
        "postgresql://user:pw@host/db"
    )

    text = lines.getvalue()
    for leaked in ("abc.def.ghi", "token=xyz", "s3cr3t-value-123456", "user:pw"):
        assert leaked not in text


def test_exceptions_are_logged_with_secrets_masked(lines: io.StringIO) -> None:
    try:
        raise RuntimeError("boom password=hunter2 s3cr3t-value-123456")
    except RuntimeError:
        logging.getLogger("a").exception("failed")

    (entry,) = records(lines)
    exc = str(entry["exc"])
    assert "RuntimeError" in exc
    assert "hunter2" not in exc and "s3cr3t-value-123456" not in exc


def test_a_formatter_never_raises_on_odd_input() -> None:
    record = logging.LogRecord("a", logging.INFO, __file__, 1, "%s %s", ("only-one",), None)
    out = JsonFormatter("svc").format(record)

    assert json.loads(out)["level"] == "INFO"
