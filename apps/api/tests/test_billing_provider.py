"""The webhook verifier gives a caller one uniform failure; the reason goes to the log only."""

import datetime as dt
import logging

import pytest

from app.services.billing_provider import MockBillingProvider, sign_payload
from app.services.errors import WebhookRejectedError

SECRET = "unit-test-webhook-secret"
NOW = dt.datetime(2030, 1, 1, 12, 0, tzinfo=dt.UTC)
BODY = b'{"id": "e1", "type": "x", "organization_id": "00000000-0000-0000-0000-000000000000"}'


def header(*, secret: str = SECRET, at: dt.datetime = NOW) -> str:
    stamp = int(at.timestamp())
    return f"t={stamp},v1={sign_payload(secret, stamp, BODY)}"


def failure(signature_header: str | None) -> str:
    provider = MockBillingProvider(SECRET, 300)
    with pytest.raises(WebhookRejectedError) as raised:
        provider.parse_webhook(raw_body=BODY, signature_header=signature_header, now=NOW)
    return str(raised.value)


def test_every_signature_failure_looks_the_same_to_the_caller() -> None:
    messages = {
        failure(None),
        failure("garbage"),
        failure("t=abc,v1=00"),
        failure(header(secret="some-other-secret")),
        failure(header(at=NOW - dt.timedelta(seconds=301))),
        failure(header(at=NOW + dt.timedelta(seconds=301))),
    }

    assert len(messages) == 1


def test_the_reason_is_logged_without_the_secret_or_the_signature(
    caplog: pytest.LogCaptureFixture,
) -> None:
    forged = header(secret="some-other-secret")
    stale = header(at=NOW - dt.timedelta(seconds=301))

    with caplog.at_level(logging.WARNING, logger="app.services.billing_provider"):
        failure(forged)
        failure(stale)

    logged = " ".join(record.getMessage() for record in caplog.records)
    assert "bad_signature" in logged
    assert "stale_signature" in logged
    for secret in (SECRET, "some-other-secret", forged.split("v1=")[1], stale.split("v1=")[1]):
        assert secret not in logged
