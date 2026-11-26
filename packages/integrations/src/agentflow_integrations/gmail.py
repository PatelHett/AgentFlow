"""Gmail connector (read-only). Requests only the `gmail.readonly` scope: it cannot send mail."""

import base64
import datetime as dt
from dataclasses import dataclass, field
from email.utils import parsedate_to_datetime
from typing import Any
from urllib.parse import urlencode

import httpx

from agentflow_integrations.connector import ConnectedAccount
from agentflow_integrations.errors import ConnectorError, ErrorCode
from agentflow_integrations.mail import EmailMessage, EmailMetadata, MailConnector
from agentflow_integrations.tokens import TokenSet

METADATA_HEADERS = ["From", "To", "Subject", "Date"]
GMAIL_READONLY = "https://www.googleapis.com/auth/gmail.readonly"
AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"  # noqa: S105 - public endpoint, not a secret
REVOKE_URL = "https://oauth2.googleapis.com/revoke"
API = "https://gmail.googleapis.com/gmail/v1/users/me"


@dataclass(frozen=True)
class GoogleClientConfig:
    client_id: str
    client_secret: str = field(repr=False)
    redirect_uri: str


def _decode(data: str) -> str:
    padded = data + "=" * (-len(data) % 4)
    return base64.urlsafe_b64decode(padded).decode("utf-8", errors="replace")


def _find_body(part: dict[str, Any], mime: str) -> str | None:
    if part.get("mimeType") == mime and part.get("body", {}).get("data"):
        return _decode(part["body"]["data"])
    for child in part.get("parts", []):
        found = _find_body(child, mime)
        if found is not None:
            return found
    return None


def _metadata(raw: dict[str, Any]) -> EmailMetadata:
    headers = {h["name"].lower(): h["value"] for h in raw.get("payload", {}).get("headers", [])}
    try:
        date = parsedate_to_datetime(headers["date"]) if "date" in headers else None
    except (TypeError, ValueError):
        date = None
    return EmailMetadata(
        message_id=raw["id"],
        thread_id=raw.get("threadId", ""),
        sender=headers.get("from"),
        to=headers.get("to"),
        subject=headers.get("subject"),
        date=date,
        snippet=raw.get("snippet", ""),
        labels=tuple(raw.get("labelIds", [])),
    )


def _error_code(response: httpx.Response) -> str | None:
    """The short provider error code only (never the description or body)."""
    try:
        body = response.json()
    except ValueError:
        return None
    error = body.get("error") if isinstance(body, dict) else None
    return error if isinstance(error, str) and len(error) < 64 else None


def _raise_for_api(response: httpx.Response) -> None:
    status = response.status_code
    if status < 400:
        return
    if status == 401:
        raise ConnectorError(ErrorCode.AUTH_EXPIRED, "provider rejected the access token")
    if status == 403:
        raise ConnectorError(ErrorCode.PERMISSION_DENIED, "provider denied access")
    if status == 404:
        raise ConnectorError(ErrorCode.NOT_FOUND, "resource not found")
    if status == 429:
        raise ConnectorError(ErrorCode.RATE_LIMITED, "provider rate limit reached")
    if status >= 500:
        raise ConnectorError(ErrorCode.UNAVAILABLE, "provider is unavailable")
    raise ConnectorError(ErrorCode.INVALID_REQUEST, f"provider rejected the request ({status})")


class GmailConnector(MailConnector):
    provider = "gmail"
    scopes = (GMAIL_READONLY,)

    def __init__(self, config: GoogleClientConfig, http: httpx.Client) -> None:
        self._config = config
        self._http = http

    def authorization_url(self, *, state: str, code_challenge: str) -> str:
        query = urlencode(
            {
                "client_id": self._config.client_id,
                "redirect_uri": self._config.redirect_uri,
                "response_type": "code",
                "scope": " ".join(self.scopes),
                "state": state,
                "code_challenge": code_challenge,
                "code_challenge_method": "S256",
                "access_type": "offline",
                "prompt": "consent",
                "include_granted_scopes": "false",
            }
        )
        return f"{AUTH_URL}?{query}"

    def _get(self, tokens: TokenSet, path: str, params: dict[str, str | list[str]]) -> object:
        try:
            response = self._http.get(
                f"{API}{path}",
                params=params,
                headers={"Authorization": f"Bearer {tokens.access_token}"},
            )
        except httpx.HTTPError:
            raise ConnectorError(ErrorCode.UNAVAILABLE, "could not reach the provider") from None
        _raise_for_api(response)
        return response.json()

    def _token_request(self, data: dict[str, str]) -> httpx.Response:
        payload = {
            "client_id": self._config.client_id,
            "client_secret": self._config.client_secret,
            **data,
        }
        try:
            return self._http.post(TOKEN_URL, data=payload)
        except httpx.HTTPError:
            raise ConnectorError(ErrorCode.UNAVAILABLE, "could not reach the provider") from None

    def exchange_code(self, *, code: str, code_verifier: str, now: dt.datetime) -> ConnectedAccount:
        response = self._token_request(
            {
                "grant_type": "authorization_code",
                "code": code,
                "code_verifier": code_verifier,
                "redirect_uri": self._config.redirect_uri,
            }
        )
        if response.status_code >= 500:
            raise ConnectorError(ErrorCode.UNAVAILABLE, "provider is unavailable")
        if response.status_code >= 400:
            raise ConnectorError(
                ErrorCode.INVALID_REQUEST,
                f"authorization code was rejected ({_error_code(response) or 'unknown'})",
            )
        body = response.json()
        tokens = TokenSet(
            access_token=body["access_token"],
            refresh_token=body.get("refresh_token"),
            expires_at=now + dt.timedelta(seconds=int(body["expires_in"])),
            scopes=tuple(str(body.get("scope", "")).split()),
        )
        # Granular consent lets the user untick permissions, and Google omits the refresh token
        # unless offline access was granted. Either way the connection would silently die.
        if not set(self.scopes) <= set(tokens.scopes):
            raise ConnectorError(
                ErrorCode.INSUFFICIENT_SCOPE, "the granted permissions do not include Gmail access"
            )
        if not tokens.refresh_token:
            raise ConnectorError(
                ErrorCode.MISSING_REFRESH_TOKEN, "the provider did not grant offline access"
            )
        profile = self._get(tokens, "/profile", {})
        if not isinstance(profile, dict) or "emailAddress" not in profile:
            raise ConnectorError(ErrorCode.UNKNOWN, "could not identify the account")
        return ConnectedAccount(str(profile["emailAddress"]), tokens)

    def refresh(self, tokens: TokenSet, now: dt.datetime) -> TokenSet:
        if not tokens.refresh_token:
            raise ConnectorError(ErrorCode.AUTH_EXPIRED, "no refresh token: reconnect the account")
        response = self._token_request(
            {"grant_type": "refresh_token", "refresh_token": tokens.refresh_token}
        )
        if response.status_code >= 500:
            raise ConnectorError(ErrorCode.UNAVAILABLE, "provider is unavailable")
        if response.status_code >= 400:
            # invalid_grant: the refresh token was revoked or expired; the user must reconnect.
            raise ConnectorError(ErrorCode.AUTH_EXPIRED, "refresh was rejected: reconnect")
        body = response.json()
        return TokenSet(
            access_token=body["access_token"],
            refresh_token=body.get("refresh_token") or tokens.refresh_token,
            expires_at=now + dt.timedelta(seconds=int(body["expires_in"])),
            scopes=tuple(str(body["scope"]).split()) if body.get("scope") else tokens.scopes,
        )

    def revoke(self, tokens: TokenSet) -> None:
        token = tokens.refresh_token or tokens.access_token
        try:
            response = self._http.post(REVOKE_URL, data={"token": token})
        except httpx.HTTPError:
            raise ConnectorError(ErrorCode.UNAVAILABLE, "could not reach the provider") from None
        if response.status_code >= 500:
            raise ConnectorError(ErrorCode.UNAVAILABLE, "provider is unavailable")

    def check(self, tokens: TokenSet) -> None:
        self._get(tokens, "/profile", {})

    def _message(self, tokens: TokenSet, message_id: str, fmt: str) -> dict[str, Any]:
        params: dict[str, str | list[str]] = {"format": fmt}
        if fmt == "metadata":
            params["metadataHeaders"] = METADATA_HEADERS
        raw = self._get(tokens, f"/messages/{message_id}", params)
        if not isinstance(raw, dict) or "id" not in raw:
            raise ConnectorError(ErrorCode.UNKNOWN, "unexpected provider response")
        return raw

    def list_unread(self, tokens: TokenSet, *, limit: int) -> list[EmailMetadata]:
        listing = self._get(tokens, "/messages", {"q": "is:unread", "maxResults": str(limit)})
        refs = listing.get("messages", []) if isinstance(listing, dict) else []
        return [_metadata(self._message(tokens, ref["id"], "metadata")) for ref in refs[:limit]]

    def list_recent(
        self, tokens: TokenSet, *, limit: int, unread_only: bool
    ) -> list[EmailMetadata]:
        params: dict[str, str | list[str]] = {"labelIds": "INBOX", "maxResults": str(limit)}
        if unread_only:
            params["q"] = "is:unread"
        listing = self._get(tokens, "/messages", params)
        refs = listing.get("messages", []) if isinstance(listing, dict) else []
        return [_metadata(self._message(tokens, ref["id"], "metadata")) for ref in refs[:limit]]

    def get_message(self, tokens: TokenSet, message_id: str) -> EmailMessage:
        raw = self._message(tokens, message_id, "full")
        payload = raw.get("payload", {})
        return EmailMessage(
            metadata=_metadata(raw),
            body_text=_find_body(payload, "text/plain"),
            body_html=_find_body(payload, "text/html"),
        )
