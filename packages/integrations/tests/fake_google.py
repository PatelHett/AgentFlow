"""An in-memory fake of Google's OAuth and Gmail HTTP endpoints, served via httpx.MockTransport.

No test ever talks to the network: the connector is handed an httpx.Client built on this fake.
"""

import base64
import json
from dataclasses import dataclass, field
from urllib.parse import parse_qs, urlparse

import httpx

ACCOUNT = "me@example.com"


def b64(text: str) -> str:
    return base64.urlsafe_b64encode(text.encode()).decode().rstrip("=")


@dataclass
class Recorded:
    method: str
    url: str
    params: dict[str, str]
    form: dict[str, str]
    authorization: str | None


@dataclass
class FakeGoogle:
    mailbox: dict[str, dict[str, object]] = field(default_factory=dict)
    valid_access_tokens: set[str] = field(default_factory=lambda: {"access-1"})
    valid_refresh_token: str = "refresh-1"
    requests: list[Recorded] = field(default_factory=list)
    gmail_status: int | None = None  # force a Gmail API status code (e.g. 403, 429, 503)
    token_error: str | None = None  # force a token endpoint error code (e.g. invalid_grant)
    refresh_count: int = 0
    revoke_status: int = 200
    granted_scope: str = "https://www.googleapis.com/auth/gmail.readonly"  # what consent returns
    omit_refresh_token: bool = False  # Google omits it when consent was not re-prompted

    def client(self) -> httpx.Client:
        return httpx.Client(transport=httpx.MockTransport(self.handle))

    def add_message(
        self,
        message_id: str,
        *,
        subject: str = "Hello",
        sender: str = "Alice <alice@example.org>",
        to: str = ACCOUNT,
        text: str | None = "Plain body",
        html: str | None = None,
        unread: bool = True,
    ) -> None:
        parts: list[dict[str, object]] = []
        if text is not None:
            parts.append({"mimeType": "text/plain", "body": {"data": b64(text)}})
        if html is not None:
            parts.append({"mimeType": "text/html", "body": {"data": b64(html)}})
        self.mailbox[message_id] = {
            "id": message_id,
            "threadId": f"t-{message_id}",
            "snippet": (text or "")[:40],
            "internalDate": "1893499200000",
            "labelIds": ["INBOX", "UNREAD"] if unread else ["INBOX"],
            "payload": {
                "mimeType": "multipart/alternative",
                "headers": [
                    {"name": "From", "value": sender},
                    {"name": "To", "value": to},
                    {"name": "Subject", "value": subject},
                    {"name": "Date", "value": "Tue, 1 Jan 2030 12:00:00 +0000"},
                    {"name": "X-Secret-Header", "value": "must-not-be-requested"},
                ],
                "parts": parts,
            },
        }

    # -- HTTP handler -------------------------------------------------------------------------
    def handle(self, request: httpx.Request) -> httpx.Response:
        url = urlparse(str(request.url))
        params = {k: v[0] for k, v in parse_qs(url.query).items()}
        form = (
            {k: v[0] for k, v in parse_qs(request.content.decode()).items()}
            if request.method == "POST"
            else {}
        )
        self.requests.append(
            Recorded(
                request.method,
                str(request.url),
                params,
                form,
                request.headers.get("authorization"),
            )
        )
        if url.hostname == "oauth2.googleapis.com" and url.path == "/token":
            return self._token(form)
        if url.hostname == "oauth2.googleapis.com" and url.path == "/revoke":
            return httpx.Response(self.revoke_status, json={})
        if url.hostname == "gmail.googleapis.com":
            return self._gmail(request, url.path, params)
        return httpx.Response(404)

    def _token(self, form: dict[str, str]) -> httpx.Response:
        if self.token_error:
            return httpx.Response(
                400, json={"error": self.token_error, "error_description": "secret detail"}
            )
        if form.get("grant_type") == "authorization_code":
            if form.get("code") != "good-code" or not form.get("code_verifier"):
                return httpx.Response(400, json={"error": "invalid_grant"})
            granted: dict[str, object] = {
                "access_token": "access-1",
                "expires_in": 3600,
                "scope": self.granted_scope,
                "token_type": "Bearer",
            }
            if not self.omit_refresh_token:
                granted["refresh_token"] = self.valid_refresh_token
            return httpx.Response(200, json=granted)
        if (
            form.get("grant_type") == "refresh_token"
            and form.get("refresh_token") == self.valid_refresh_token
        ):
            self.refresh_count += 1
            new = f"access-{self.refresh_count + 1}"
            self.valid_access_tokens.add(new)
            return httpx.Response(
                200,
                json={
                    "access_token": new,
                    "expires_in": 3600,
                    "scope": "https://www.googleapis.com/auth/gmail.readonly",
                    "token_type": "Bearer",
                },
            )
        return httpx.Response(400, json={"error": "invalid_grant"})

    def _gmail(self, request: httpx.Request, path: str, params: dict[str, str]) -> httpx.Response:
        bearer = (request.headers.get("authorization") or "").removeprefix("Bearer ")
        if bearer not in self.valid_access_tokens:
            return httpx.Response(401, json={"error": {"code": 401, "message": "bad token"}})
        if self.gmail_status is not None:
            return httpx.Response(
                self.gmail_status, json={"error": {"message": "echo of secret " + bearer}}
            )
        if path == "/gmail/v1/users/me/profile":
            return httpx.Response(200, json={"emailAddress": ACCOUNT})
        if path == "/gmail/v1/users/me/messages":
            unread_only = params.get("q") == "is:unread"
            unread = [
                {"id": m["id"], "threadId": m["threadId"]}
                for m in self.mailbox.values()
                if ("UNREAD" in m["labelIds"] or not unread_only)  # type: ignore[operator]
                and params.get("labelIds", "INBOX") in m["labelIds"]  # type: ignore[operator]
            ]
            limit = int(params.get("maxResults", "100"))
            return httpx.Response(
                200, content=json.dumps({"messages": unread[:limit]} if unread else {})
            )
        message_id = path.rsplit("/", 1)[-1]
        found = self.mailbox.get(message_id)
        if found is None:
            return httpx.Response(404, json={"error": {"message": "not found"}})
        return httpx.Response(200, json=found)
