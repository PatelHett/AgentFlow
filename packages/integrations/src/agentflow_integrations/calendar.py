"""Calendar-reading contract and a deterministic mock (no real Google Calendar yet).

Event titles, descriptions and attendee names come from other people: like mail content they are
untrusted DATA and must never be treated as instructions (see ``agentflow_integrations.mail``).
"""

import datetime as dt
from abc import abstractmethod
from dataclasses import dataclass

from agentflow_integrations.connector import ConnectedAccount, Connector
from agentflow_integrations.errors import ConnectorError, ErrorCode
from agentflow_integrations.tokens import TokenSet

MOCK_CALENDAR_SCOPE = "mock.calendar.readonly"


@dataclass(frozen=True)
class CalendarEvent:
    event_id: str
    title: str
    start: dt.datetime
    end: dt.datetime
    location: str | None = None
    attendees: tuple[str, ...] = ()


class CalendarConnector(Connector):
    """A connector that can read (never change) a calendar."""

    @abstractmethod
    def list_events(
        self, tokens: TokenSet, *, start: dt.datetime, end: dt.datetime, limit: int
    ) -> list[CalendarEvent]:
        """Events starting in ``[start, end)``, earliest first, at most ``limit``."""


class MockCalendarConnector(CalendarConnector):
    provider = "mock_calendar"
    scopes = (MOCK_CALENDAR_SCOPE,)

    def __init__(self, account: str = "mock@example.com") -> None:
        self.account = account
        self._events: list[CalendarEvent] = []
        self._failure: ErrorCode | None = None

    def add_event(self, event: CalendarEvent) -> None:
        self._events.append(event)

    def fail_with(self, code: ErrorCode | None) -> None:
        self._failure = code

    def list_events(
        self, tokens: TokenSet, *, start: dt.datetime, end: dt.datetime, limit: int
    ) -> list[CalendarEvent]:
        if self._failure is not None:
            raise ConnectorError(self._failure)
        inside = [e for e in self._events if start <= e.start < end]
        return sorted(inside, key=lambda e: e.start)[:limit]

    def authorization_url(self, *, state: str, code_challenge: str) -> str:
        return f"https://mock.invalid/calendar/authorize?state={state}"

    def exchange_code(self, *, code: str, code_verifier: str, now: dt.datetime) -> ConnectedAccount:
        tokens = TokenSet("mock-cal-access", "mock-cal-refresh", now + dt.timedelta(hours=1), ())
        return ConnectedAccount(self.account, tokens)

    def refresh(self, tokens: TokenSet, now: dt.datetime) -> TokenSet:
        return TokenSet(tokens.access_token, tokens.refresh_token, now + dt.timedelta(hours=1), ())

    def revoke(self, tokens: TokenSet) -> None:
        return None

    def check(self, tokens: TokenSet) -> None:
        if self._failure is not None:
            raise ConnectorError(self._failure)
