"""Seam 2: secrets, tokens and credentials never reach structured logs or API responses."""

from agentflow_execution import REDACTED, redact


def test_values_under_secret_like_keys_are_replaced_at_any_depth() -> None:
    value = {
        "user": "ada",
        "password": "hunter2",
        "nested": {"api_key": "sk-live-abc", "items": [{"refresh_token": "r1", "ok": 1}]},
        "Authorization": "Bearer abc.def.ghi",
        "client_secret": "s3cr3t",
    }

    result = redact(value)

    assert result == {
        "user": "ada",
        "password": REDACTED,
        "nested": {"api_key": REDACTED, "items": [{"refresh_token": REDACTED, "ok": 1}]},
        "Authorization": REDACTED,
        "client_secret": REDACTED,
    }


def test_the_input_is_not_mutated() -> None:
    value = {"token": "abc", "list": [{"password": "x"}]}

    redact(value)

    assert value == {"token": "abc", "list": [{"password": "x"}]}


def test_secrets_embedded_in_free_text_are_masked() -> None:
    message = (
        "call failed: Authorization: Bearer abcDEF123.tok-en_x "
        "url=https://bob:pa55word@host/path?access_token=zzz123&x=1 "
        "key sk-proj-ABCDEFGHIJKLMNOP1234 jwt eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxIn0.c2ln"
    )

    result = redact(message)

    assert isinstance(result, str)
    for leaked in ("abcDEF123", "pa55word", "zzz123", "ABCDEFGHIJKLMNOP1234", "c2ln"):
        assert leaked not in result
    assert "call failed" in result
    assert "x=1" in result


def test_non_secret_data_is_preserved() -> None:
    value = {"n": 3, "ok": True, "none": None, "tokens_used": 12, "text": "hello", "l": [1, 2]}

    assert redact(value) == value


def test_email_bodies_are_dropped_only_when_asked() -> None:
    event = {"subject": "Hi", "body": "private words", "html_body": "<p>x</p>", "to": "a@b.c"}

    logged = redact(event, email_bodies=True)

    assert logged == {"subject": "Hi", "body": REDACTED, "html_body": REDACTED, "to": "a@b.c"}
    assert redact(event)["body"] == "private words"
