"""ADR-031: one redaction function with the union of the former tool and execution rule sets."""

import pytest

from agentflow_llm.redaction import LOG_LIMITS, REDACTED, WIDE_LIMITS, redact, redact_text
from agentflow_llm.untrusted import RedactionError


def test_rules_that_only_the_tools_redactor_had() -> None:
    text = "token ya29.a0AfH6SMBxxxxxxxxxxx and ?access_token=abc123 and Basic dXNlcjpwYXNz"
    cleaned = redact_text(text)
    assert "a0AfH6SMB" not in cleaned
    assert "abc123" not in cleaned
    assert "dXNlcjpwYXNz" not in cleaned


def test_known_secret_values_are_replaced_wherever_they_appear() -> None:
    cleaned = redact({"note": "sent s3cretvalue upstream"}, known_secrets=("s3cretvalue",))
    assert "s3cretvalue" not in str(cleaned)


def test_unknown_header_values_are_redacted_and_safe_ones_kept() -> None:
    cleaned = redact({"headers": {"X-Auth": "abc", "Accept": "text/html", "X-Session": "z"}})
    assert cleaned["headers"] == {"X-Auth": REDACTED, "Accept": "text/html", "X-Session": REDACTED}


def test_json_held_in_a_string_is_redacted_by_key() -> None:
    cleaned = redact({"body": '{"password": "hunter2", "ok": 1}'}, email_bodies=False)
    assert "hunter2" not in cleaned["body"]
    assert '"ok": 1' in cleaned["body"]


def test_rules_that_only_the_execution_redactor_had() -> None:
    text = "jwt eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxIn0.c2ln url=https://bob:pa55word@host/x"
    cleaned = redact_text(text)
    assert "c2ln" not in cleaned
    assert "pa55word" not in cleaned
    assert redact({"sessionId": "s", "sig": "x", "pwd": "p"}) == {
        "sessionId": REDACTED,
        "sig": REDACTED,
        "pwd": REDACTED,
    }
    assert redact(b"bytes") == REDACTED


def test_message_bodies_are_dropped_by_default_and_kept_when_asked() -> None:
    event = {"subject": "Hi", "body": "private", "body_text": "private", "snippet": "private"}
    assert redact(event) == {
        "subject": "Hi",
        "body": REDACTED,
        "body_text": REDACTED,
        "snippet": REDACTED,
    }
    assert redact(event, email_bodies=False) == event


def test_compound_secret_key_names_are_redacted_but_counters_are_not() -> None:
    cleaned = redact({"accessToken": "a", "xapikey": "b", "tokens_used": 12, "monkey": 1})
    assert cleaned == {"accessToken": REDACTED, "xapikey": REDACTED, "tokens_used": 12, "monkey": 1}


def test_log_limits_truncate_strings_and_lists() -> None:
    cleaned = redact({"s": "x" * 900, "l": list(range(80))}, limits=LOG_LIMITS)
    assert cleaned["s"].endswith("[truncated]") and len(cleaned["s"]) < 520
    assert len(cleaned["l"]) == 50


def test_wide_limits_keep_what_the_log_limits_cut() -> None:
    cleaned = redact({"s": "x" * 900}, limits=WIDE_LIMITS)
    assert cleaned["s"] == "x" * 900


def test_complete_mode_truncates_nothing_but_still_removes_credentials() -> None:
    cleaned = redact({"s": "x" * 900 + " password=hunter2", "l": list(range(80))}, complete=True)
    assert "hunter2" not in cleaned["s"]
    assert len(cleaned["s"]) > 800
    assert len(cleaned["l"]) == 80


class _Explodes:
    def __str__(self) -> str:
        raise RuntimeError("boom")


def test_a_redaction_failure_fails_closed_with_a_typed_error() -> None:
    with pytest.raises(RedactionError):
        redact({"x": _Explodes()})


def test_deep_nesting_is_replaced_not_passed_through() -> None:
    value: object = "password=hunter2"
    for _ in range(5000):
        value = {"k": [value]}
    assert "hunter2" not in str(redact(value))
