"""A deterministic in-memory mail connector for tests and local development (no network)."""

import datetime as dt

from agentflow_integrations.connector import ConnectedAccount
from agentflow_integrations.errors import ConnectorError, ErrorCode
from agentflow_integrations.mail import EmailMessage, EmailMetadata, MailConnector
from agentflow_integrations.tokens import TokenSet

MOCK_SCOPE = "mock.readonly"


class MockMailConnector(MailConnector):
    provider = "mock"
    scopes = (MOCK_SCOPE,)

    def __init__(
        self,
        account: str = "mock@example.com",
        good_code: str = "good-code",
        *,
        newest_first: bool = False,
    ) -> None:
        # newest_first=True lists unread mail by date, newest first, like the real Gmail API.
        self.newest_first = newest_first
        self.account = account
        self.good_code = good_code
        self.revoked = False
        self.refresh_calls = 0
        self._failure: ErrorCode | None = None
        self._messages: dict[str, tuple[EmailMessage, bool]] = {}

    # -- scripting helpers --------------------------------------------------------------------
    def add_message(
        self,
        message_id: str,
        *,
        text: str | None = "Plain body",
        html: str | None = None,
        unread: bool = True,
        subject: str = "Hello",
        sender: str = "Alice <alice@example.org>",
        date: dt.datetime | None = None,
    ) -> None:
        # Without an explicit date, later messages are newer (one minute apart).
        when = date or dt.datetime(2030, 1, 1, 12, 0, tzinfo=dt.UTC) + dt.timedelta(
            minutes=len(self._messages)
        )
        metadata = EmailMetadata(
            message_id=message_id,
            thread_id=f"t-{message_id}",
            sender=sender,
            to=self.account,
            subject=subject,
            date=when,
            snippet=(text or "")[:40],
            labels=("INBOX", "UNREAD") if unread else ("INBOX",),
        )
        self._messages[message_id] = (EmailMessage(metadata, text, html), unread)

    def fail_with(self, code: ErrorCode | None) -> None:
        """Make every following data call fail with this normalized code (None to stop)."""
        self._failure = code

    def _maybe_fail(self) -> None:
        if self._failure is not None:
            raise ConnectorError(self._failure)

    # -- Connector ----------------------------------------------------------------------------
    def authorization_url(self, *, state: str, code_challenge: str) -> str:
        return f"https://mock.invalid/authorize?state={state}&code_challenge={code_challenge}"

    def exchange_code(self, *, code: str, code_verifier: str, now: dt.datetime) -> ConnectedAccount:
        if code != self.good_code or not code_verifier:
            raise ConnectorError(ErrorCode.INVALID_REQUEST, "authorization code was rejected")
        tokens = TokenSet("mock-access-0", "mock-refresh", now + dt.timedelta(hours=1), self.scopes)
        return ConnectedAccount(self.account, tokens)

    def refresh(self, tokens: TokenSet, now: dt.datetime) -> TokenSet:
        if self._failure is ErrorCode.AUTH_EXPIRED:
            raise ConnectorError(ErrorCode.AUTH_EXPIRED, "refresh was rejected: reconnect")
        self.refresh_calls += 1
        return TokenSet(
            f"mock-access-{self.refresh_calls}",
            tokens.refresh_token,
            now + dt.timedelta(hours=1),
            tokens.scopes,
        )

    def revoke(self, tokens: TokenSet) -> None:
        self.revoked = True

    def check(self, tokens: TokenSet) -> None:
        self._maybe_fail()

    # -- MailConnector ------------------------------------------------------------------------
    def list_unread(self, tokens: TokenSet, *, limit: int) -> list[EmailMetadata]:
        self._maybe_fail()
        unread = [m.metadata for m, is_unread in self._messages.values() if is_unread]
        if self.newest_first:
            unread.sort(
                key=lambda m: m.date or dt.datetime.min.replace(tzinfo=dt.UTC), reverse=True
            )
        return unread[:limit]

    def list_recent(
        self, tokens: TokenSet, *, limit: int, unread_only: bool
    ) -> list[EmailMetadata]:
        self._maybe_fail()
        floor = dt.datetime.min.replace(tzinfo=dt.UTC)
        chosen = [
            m.metadata for m, is_unread in self._messages.values() if is_unread or not unread_only
        ]
        chosen.sort(key=lambda m: m.date or floor, reverse=True)  # newest first, like the inbox
        return chosen[:limit]

    def get_message(self, tokens: TokenSet, message_id: str) -> EmailMessage:
        self._maybe_fail()
        found = self._messages.get(message_id)
        if found is None:
            raise ConnectorError(ErrorCode.NOT_FOUND, "message not found")
        return found[0]
