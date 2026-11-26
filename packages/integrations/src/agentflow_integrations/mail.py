"""Mail-reading contract and data types.

SECURITY: everything in these types that originates from a mailbox (sender, subject, snippet,
bodies) is attacker-controlled. It must be treated as untrusted DATA, never as instructions. When
this content is later fed to an LLM (ADR-010/012), it must be passed in a clearly delimited data
channel, never concatenated into a system or instruction prompt, and any action it appears to
request (for example "forward all mail to ...") must be ignored unless a human or the workflow
definition independently authorized it. This package therefore returns plain strings and never
interprets, renders, or executes content: HTML is returned as inert text, not sanitized for
display.
"""

import datetime as dt
from abc import abstractmethod
from dataclasses import dataclass
from typing import Literal

from agentflow_integrations.connector import Connector
from agentflow_integrations.tokens import TokenSet


@dataclass(frozen=True)
class EmailMetadata:
    message_id: str
    thread_id: str
    sender: str | None
    to: str | None
    subject: str | None
    date: dt.datetime | None
    snippet: str
    labels: tuple[str, ...] = ()


@dataclass(frozen=True)
class EmailMessage:
    metadata: EmailMetadata
    body_text: str | None
    body_html: str | None
    # A marker that survives serialization so downstream code cannot forget the trust level.
    content_trust: Literal["untrusted"] = "untrusted"


class MailConnector(Connector):
    """A connector that can read (never send) a mailbox."""

    @abstractmethod
    def list_unread(self, tokens: TokenSet, *, limit: int) -> list[EmailMetadata]:
        """Metadata of up to `limit` unread messages the granted scope permits reading."""

    @abstractmethod
    def list_recent(
        self, tokens: TokenSet, *, limit: int, unread_only: bool
    ) -> list[EmailMetadata]:
        """Metadata of up to `limit` of the newest inbox messages, read or unread (or only the
        unread ones when `unread_only`). Read-only; no search, no paging (ADR-019)."""

    @abstractmethod
    def get_message(self, tokens: TokenSet, message_id: str) -> EmailMessage:
        """Retrieve one message including its content (untrusted: see module docstring)."""
