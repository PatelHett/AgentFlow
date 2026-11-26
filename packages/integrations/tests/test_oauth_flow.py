"""Seam 1: the OAuth authorization-code flow with PKCE, through the Connector interface."""

import datetime as dt
from urllib.parse import parse_qs, urlparse

import pytest
from fake_google import ACCOUNT, FakeGoogle

from agentflow_integrations import (
    ConnectorError,
    ErrorCode,
    GmailConnector,
    GoogleClientConfig,
    generate_pkce,
    generate_state,
)

NOW = dt.datetime(2030, 1, 1, tzinfo=dt.UTC)
CONFIG = GoogleClientConfig(
    client_id="client-id.apps.googleusercontent.com",
    client_secret="client-secret-value",
    redirect_uri="http://localhost:8000/integrations/gmail/callback",
)


def test_pkce_challenge_matches_the_rfc_7636_worked_example() -> None:
    from agentflow_integrations import code_challenge

    verifier = "dBjftJeZ4CVP-mB92K27uhbUJU1p1r_wW1gFWFOEjXk"

    assert code_challenge(verifier) == "E9Melhoa2OwvFrEMTJguCHaoeK1t8URWbuGJSstw-cM"


def test_generated_pkce_pairs_and_states_are_unique_and_long() -> None:
    pairs = [generate_pkce() for _ in range(20)]
    states = {generate_state() for _ in range(20)}

    assert len({p.verifier for p in pairs}) == 20
    assert all(43 <= len(p.verifier) <= 128 for p in pairs)
    assert len(states) == 20
    assert all(len(s) >= 32 for s in states)


def test_authorization_url_carries_state_pkce_and_only_the_readonly_scope() -> None:
    gmail = GmailConnector(CONFIG, FakeGoogle().client())
    pkce = generate_pkce()

    url = urlparse(gmail.authorization_url(state="the-state", code_challenge=pkce.challenge))
    query = {k: v[0] for k, v in parse_qs(url.query).items()}

    assert url.netloc == "accounts.google.com"
    assert query["state"] == "the-state"
    assert query["code_challenge"] == pkce.challenge
    assert query["code_challenge_method"] == "S256"
    assert query["response_type"] == "code"
    assert query["client_id"] == CONFIG.client_id
    assert query["redirect_uri"] == CONFIG.redirect_uri
    assert query["scope"] == "https://www.googleapis.com/auth/gmail.readonly"
    assert query["access_type"] == "offline"
    assert "client_secret" not in query


def test_code_exchange_sends_the_pkce_verifier_and_returns_the_connected_account() -> None:
    google = FakeGoogle()
    gmail = GmailConnector(CONFIG, google.client())

    account = gmail.exchange_code(code="good-code", code_verifier="the-verifier", now=NOW)

    sent = google.requests[0].form
    assert sent["code_verifier"] == "the-verifier"
    assert sent["redirect_uri"] == CONFIG.redirect_uri
    assert account.external_account_id == ACCOUNT
    assert account.tokens.access_token == "access-1"
    assert account.tokens.refresh_token == "refresh-1"
    assert account.tokens.expires_at == NOW + dt.timedelta(seconds=3600)
    assert account.tokens.scopes == ("https://www.googleapis.com/auth/gmail.readonly",)


def test_code_exchange_rejects_a_grant_without_the_gmail_readonly_scope() -> None:
    # Granular consent: the user unticked the Gmail permission but approved the rest.
    google = FakeGoogle(granted_scope="openid https://www.googleapis.com/auth/userinfo.email")
    gmail = GmailConnector(CONFIG, google.client())

    with pytest.raises(ConnectorError) as raised:
        gmail.exchange_code(code="good-code", code_verifier="v", now=NOW)

    assert raised.value.code is ErrorCode.INSUFFICIENT_SCOPE
    assert "access-1" not in str(raised.value)


def test_code_exchange_accepts_extra_scopes_alongside_gmail_readonly() -> None:
    scope = "openid https://www.googleapis.com/auth/gmail.readonly"
    gmail = GmailConnector(CONFIG, FakeGoogle(granted_scope=scope).client())

    account = gmail.exchange_code(code="good-code", code_verifier="v", now=NOW)

    assert "https://www.googleapis.com/auth/gmail.readonly" in account.tokens.scopes


def test_code_exchange_rejects_a_grant_without_a_refresh_token() -> None:
    gmail = GmailConnector(CONFIG, FakeGoogle(omit_refresh_token=True).client())

    with pytest.raises(ConnectorError) as raised:
        gmail.exchange_code(code="good-code", code_verifier="v", now=NOW)

    assert raised.value.code is ErrorCode.MISSING_REFRESH_TOKEN
