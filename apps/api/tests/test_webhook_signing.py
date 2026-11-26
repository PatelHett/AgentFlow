"""ADR-028 acceptance: the signing scheme, as pure functions (no database)."""

import hmac
from collections.abc import Callable
from typing import Any

import pytest

from app.services import webhook_signing
from app.services.webhook_signing import compute_signature, verify_signature

# The worked example from the ADR. The digest was computed independently with openssl:
#   printf '%s.%s' "$TS" "$BODY" | openssl dgst -sha256 -hmac "$SECRET" -hex
SECRET = "afwh_0123456789abcdefghijklmnopqrstuvwxyzABCDEFG"
TIMESTAMP = "1764100000"
BODY = b'{"order_id":"A-1001","total":42}'
DIGEST = "53ae7cc4f6faf9ce22eedab5c23f69680fa379e797a24c87069c8c37a48f5fbf"
OLD_SECRET = "afwh_previous-secret-0123456789abcdefghijklmnopq"


def check(secrets: list[str], timestamp: str | None, signature: str | None, now: float) -> bool:
    return verify_signature(
        secrets, timestamp_header=timestamp, signature_header=signature, body=BODY, now=now
    )


def test_the_documented_worked_example_verifies() -> None:
    assert compute_signature(SECRET, TIMESTAMP, BODY) == f"v1={DIGEST}"
    assert check([SECRET], TIMESTAMP, f"v1={DIGEST}", 1764100000.0)


def test_a_tampered_body_a_wrong_secret_and_malformed_headers_do_not_verify() -> None:
    good = f"v1={DIGEST}"
    now = 1764100000.0

    assert not verify_signature(
        [SECRET], timestamp_header=TIMESTAMP, signature_header=good, body=BODY + b" ", now=now
    )
    assert not check([OLD_SECRET], TIMESTAMP, good, now)
    assert not check([SECRET], None, good, now)
    assert not check([SECRET], TIMESTAMP, None, now)
    assert not check([SECRET], "17641000x0", good, now)
    assert not check([SECRET], "1764100000" + "0" * 3, good, now)  # more than 12 digits
    assert not check([SECRET], TIMESTAMP, f"v2={DIGEST}", now)
    assert not check([SECRET], TIMESTAMP, f"v1={DIGEST.upper()}", now)
    assert not check([SECRET], TIMESTAMP, f"v1={DIGEST[:-1]}", now)
    assert not check([SECRET], TIMESTAMP, "v1=" + "a" * 300, now)


@pytest.mark.parametrize(
    ("skew", "accepted"), [(-299, True), (-300, True), (-301, False), (299, True), (301, False)]
)
def test_the_timestamp_tolerance_is_five_minutes_in_both_directions(
    skew: int, accepted: bool
) -> None:
    now = 1764100000.0 - skew  # the receiver's clock, so the request is `skew` seconds old/new

    assert check([SECRET], TIMESTAMP, f"v1={DIGEST}", now) is accepted


def test_both_secrets_are_always_compared_with_compare_digest(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[tuple[Any, Any]] = []
    real: Callable[[Any, Any], bool] = hmac.compare_digest

    def spy(a: Any, b: Any) -> bool:  # noqa: ANN401
        calls.append((a, b))
        return real(a, b)

    monkeypatch.setattr(webhook_signing.hmac, "compare_digest", spy)
    now = 1764100000.0
    current = compute_signature(SECRET, TIMESTAMP, BODY)

    # During an overlap the CURRENT secret matches: the previous one is still compared.
    assert check([SECRET, OLD_SECRET], TIMESTAMP, current, now)
    assert len(calls) == 2
    assert calls[0][0] != calls[1][0]  # two different expected digests, not one compared twice
    # The previous secret matches: both comparisons still run, in the same order.
    calls.clear()
    assert check([OLD_SECRET, SECRET], TIMESTAMP, current, now)
    assert len(calls) == 2
    # Without an overlap, and for malformed or missing headers, the amount of work is the same.
    for secrets, timestamp, signature in (
        ([SECRET], TIMESTAMP, current),
        ([SECRET], None, None),
        ([SECRET], "bad", "v1=zz"),
        ([SECRET, OLD_SECRET], TIMESTAMP, "wrong"),
    ):
        calls.clear()
        check(secrets, timestamp, signature, now)
        assert len(calls) == 2
