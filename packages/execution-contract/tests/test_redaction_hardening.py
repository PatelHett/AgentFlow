"""ADR-016 hardening: a corpus of realistic secrets. Every case fails if the secret leaks."""

from agentflow_execution import REDACTED, redact

_SECRET_KEYS = [
    "key",
    "Key",
    "pwd",
    "jwt",
    "sessionid",
    "session_id",
    "sessionId",
    "sig",
    "X-Amz-Signature",
    "x-amz-security-token",
    "db_pwd",
    "userJwt",
]


def test_realistic_secret_dict_keys_are_redacted() -> None:
    for key in _SECRET_KEYS:
        assert redact({key: "S3CR3TVALUE"}) == {key: REDACTED}, key
        assert redact({"a": [{key: "S3CR3TVALUE"}]}) == {"a": [{key: REDACTED}]}, key


def test_keys_that_merely_contain_key_are_preserved() -> None:
    assert redact({"monkey": 1, "keyboard": 2, "sort_key_order": 3}) == {
        "monkey": 1,
        "keyboard": 2,
        "sort_key_order": 3,
    }


_SECRET_TEXTS = [
    ("Authorization: Basic dXNlcjpwYXNzd29yZDEyMw==", "dXNlcjpwYXNzd29yZDEyMw"),
    ("GET https://api.example.com/v1/x?key=AIzaSyD4mpl3K3yValue&q=1", "AIzaSyD4mpl3K3yValue"),
    (
        "https://bucket.s3.amazonaws.com/o?X-Amz-Signature=abcdef0123456789&X-Amz-Expires=60",
        "abcdef0123456789",
    ),
    ("https://cdn.example.com/f?sig=Zm9vYmFyc2lnbmF0dXJl&e=1", "Zm9vYmFyc2lnbmF0dXJl"),
    ("OperationalError: password: hunter2 rejected", "hunter2"),
    ("failed with password = 'correct horse battery'", "correct horse battery"),
    ('{"password": "hunter2", "user": "ada"}', "hunter2"),
    ("connection error pwd=letmein123 host=db", "letmein123"),
    ("token: abc123tokenvalue", "abc123tokenvalue"),
    ("client_secret: s3cr3tclientvalue", "s3cr3tclientvalue"),
    ("X-Api-Key: 9f8e7d6c5b4a39281706", "9f8e7d6c5b4a39281706"),
]


def test_realistic_secrets_in_free_text_are_masked() -> None:
    for text, secret in _SECRET_TEXTS:
        result = redact(text)
        assert isinstance(result, str)
        assert secret not in result, text


def test_exception_style_text_keeps_non_secret_context() -> None:
    result = redact("OperationalError: password: hunter2 rejected for host db1")

    assert "hunter2" not in result
    assert "OperationalError" in result
    assert "host db1" in result


def test_bytes_values_never_pass_through() -> None:
    assert redact({"blob": b"password=hunter2", "ba": bytearray(b"x"), "mv": memoryview(b"y")}) == {
        "blob": REDACTED,
        "ba": REDACTED,
        "mv": REDACTED,
    }
    assert redact([b"secret"]) == [REDACTED]


def test_sets_are_walked_not_passed_through() -> None:
    assert "abc.def.ghi" not in str(redact({"s": {"Bearer abc.def.ghi"}}))


def test_deep_nesting_fails_closed_without_recursion_error() -> None:
    value: object = "password=hunter2"
    for _ in range(5000):
        value = {"k": [value]}

    result = redact(value)

    assert "hunter2" not in str(result)
    assert REDACTED in str(result)


def test_self_referencing_structures_terminate() -> None:
    loop: dict[str, object] = {"a": 1}
    loop["self"] = loop

    assert "self" in redact(loop)


def test_oversized_strings_are_truncated_and_a_secret_past_the_cap_cannot_leak() -> None:
    result = redact("x" * 200_000 + " password=hunter2")

    assert isinstance(result, str)
    assert "hunter2" not in result
    assert len(result) < 100_000


def test_oversized_containers_are_truncated() -> None:
    assert len(redact(list(range(100_000)))) < 100_000
