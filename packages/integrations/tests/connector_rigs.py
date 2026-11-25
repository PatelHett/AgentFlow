"""Interchangeable rigs so the same contract tests run against every mail connector."""

import datetime as dt
from dataclasses import dataclass
from typing import Protocol

from fake_google import ACCOUNT, FakeGoogle

from agentflow_integrations import (
    ErrorCode,
    GmailConnector,
    GoogleClientConfig,
    MockMailConnector,
    TokenSet,
)
from agentflow_integrations.mail import MailConnector

NOW = dt.datetime(2030, 1, 1, tzinfo=dt.UTC)
CONFIG = GoogleClientConfig("cid", "csecret", "http://localhost:8000/integrations/gmail/callback")
STATUS_FOR = {
    ErrorCode.AUTH_EXPIRED: 401,
    ErrorCode.PERMISSION_DENIED: 403,
    ErrorCode.NOT_FOUND: 404,
    ErrorCode.RATE_LIMITED: 429,
    ErrorCode.UNAVAILABLE: 503,
}


class Rig(Protocol):
    @property
    def connector(self) -> MailConnector: ...
    @property
    def tokens(self) -> TokenSet: ...

    def add_message(
        self, message_id: str, *, text: str | None = ..., html: str | None = ..., unread: bool = ...
    ) -> None: ...
    def fail_with(self, code: ErrorCode) -> None: ...


@dataclass
class GmailRig:
    google: FakeGoogle
    connector: GmailConnector
    tokens: TokenSet

    @classmethod
    def build(cls) -> "GmailRig":
        google = FakeGoogle()
        tokens = TokenSet("access-1", "refresh-1", NOW + dt.timedelta(hours=1), ())
        return cls(google, GmailConnector(CONFIG, google.client()), tokens)

    def add_message(
        self,
        message_id: str,
        *,
        text: str | None = "Plain body",
        html: str | None = None,
        unread: bool = True,
    ) -> None:
        self.google.add_message(message_id, text=text, html=html, unread=unread)

    def fail_with(self, code: ErrorCode) -> None:
        self.google.gmail_status = STATUS_FOR[code]


@dataclass
class MockRig:
    connector: MockMailConnector
    tokens: TokenSet

    @classmethod
    def build(cls) -> "MockRig":
        return cls(
            MockMailConnector(account=ACCOUNT),
            TokenSet("access-1", "refresh-1", NOW + dt.timedelta(hours=1), ()),
        )

    def add_message(
        self,
        message_id: str,
        *,
        text: str | None = "Plain body",
        html: str | None = None,
        unread: bool = True,
    ) -> None:
        self.connector.add_message(message_id, text=text, html=html, unread=unread)

    def fail_with(self, code: ErrorCode) -> None:
        self.connector.fail_with(code)
