"""ADR-019 seam: `mailbox.read(limit, unread_only)` through the registry."""

import datetime as dt
from typing import Any

import pytest
from tool_support import ORG_A, builtin_rig, utc

from agentflow_integrations import (
    EmailMessage,
    EmailMetadata,
    MailConnector,
    MockMailConnector,
    TokenSet,
)
from agentflow_tools import ToolInputError
from agentflow_tools.mail_tools import MAILBOX_BODY_CAP_BYTES

pytestmark = pytest.mark.anyio


def _mailbox() -> MockMailConnector:
    mail = MockMailConnector()
    for n in range(1, 9):
        mail.add_message(f"u{n}", text=f"body {n}", date=utc(2030, 1, n), unread=True)
    mail.add_message("r-new", text="read, newest", date=utc(2030, 1, 20), unread=False)
    mail.add_message("r-old", text="read, oldest", date=utc(2029, 12, 1), unread=False)
    return mail


async def _read(mail: MailConnector, **arguments: Any) -> dict[str, Any]:  # noqa: ANN401
    rig = builtin_rig(mail=mail)
    return await rig.runner.run(rig.request("mailbox.read", arguments, connection_id="mail-1"))


async def test_returns_the_n_newest_messages_read_or_unread() -> None:
    result = await _read(_mailbox(), limit=3, unread_only=False)

    assert [m["message_id"] for m in result["messages"]] == ["r-new", "u8", "u7"]
    assert result["count"] == 3


async def test_returns_the_n_newest_unread_messages() -> None:
    result = await _read(_mailbox(), limit=3, unread_only=True)

    assert [m["message_id"] for m in result["messages"]] == ["u8", "u7", "u6"]


async def test_the_default_limit_is_five() -> None:
    result = await _read(_mailbox())

    assert len(result["messages"]) == 5


@pytest.mark.parametrize("limit", [0, 51, -1])
async def test_a_limit_outside_one_to_fifty_is_rejected(limit: int) -> None:
    with pytest.raises(ToolInputError):
        await _read(_mailbox(), limit=limit)


@pytest.mark.parametrize("limit", [1, 50])
async def test_the_limit_bounds_are_accepted(limit: int) -> None:
    result = await _read(_mailbox(), limit=limit)

    assert 1 <= result["count"] <= limit


async def test_there_is_no_search_paging_or_filter_argument() -> None:
    for extra in ({"query": "invoice"}, {"page": 2}, {"sender": "a@b.c"}, {"label": "X"}):
        with pytest.raises(ToolInputError):
            await _read(_mailbox(), **extra)


async def test_a_long_body_is_truncated_to_the_byte_cap_and_marked() -> None:
    mail = MockMailConnector()
    mail.add_message("big", text="é" * 20_000)  # 40,000 bytes
    mail.add_message("small", text="short", date=utc(2030, 1, 1))

    result = await _read(mail, limit=2)

    by_id = {m["message_id"]: m for m in result["messages"]}
    assert MAILBOX_BODY_CAP_BYTES == 16 * 1024
    assert len(by_id["big"]["body_text"].encode()) <= MAILBOX_BODY_CAP_BYTES
    assert by_id["big"]["truncated"] is True
    assert by_id["small"]["truncated"] is False
    assert by_id["small"]["body_text"] == "short"


async def test_messages_are_marked_untrusted() -> None:
    result = await _read(_mailbox(), limit=1)

    assert result["messages"][0]["content_trust"] == "untrusted"


class SpyMail(MockMailConnector):
    """Records every call the tool makes to the connector."""

    def __init__(self) -> None:
        super().__init__()
        self.calls: list[str] = []

    def list_recent(
        self, tokens: TokenSet, *, limit: int, unread_only: bool
    ) -> list[EmailMetadata]:
        self.calls.append("list_recent")
        return super().list_recent(tokens, limit=limit, unread_only=unread_only)

    def get_message(self, tokens: TokenSet, message_id: str) -> EmailMessage:
        self.calls.append("get_message")
        return super().get_message(tokens, message_id)


async def test_only_read_operations_are_reachable_and_the_tool_declares_a_read() -> None:
    spy = SpyMail()
    spy.add_message("m1", date=utc(2030, 1, 1))
    rig = builtin_rig(mail=spy)

    await rig.runner.run(rig.request("mailbox.read", {"limit": 1}, connection_id="mail-1"))

    assert set(spy.calls) <= {"list_recent", "get_message"}
    descriptor = rig.registry.describe("mailbox.read")
    assert descriptor.side_effects == "read"
    assert descriptor.requires_approval is False
    assert descriptor.connection_kind == "mail"
    assert ORG_A and dt  # shared fixtures


async def test_each_message_says_whether_it_is_unread() -> None:
    result = await _read(_mailbox(), limit=3, unread_only=False)

    assert {m["message_id"]: m["unread"] for m in result["messages"]} == {
        "r-new": False,
        "u8": True,
        "u7": True,
    }


async def test_max_body_chars_can_only_shorten_a_body() -> None:
    mail = MockMailConnector()
    mail.add_message("big", text="x" * 5000, date=utc(2030, 1, 1))

    short = (await _read(mail, limit=1, max_body_chars=300))["messages"][0]
    assert len(short["body_text"]) == 300
    assert short["truncated"] is True

    with pytest.raises(ToolInputError):
        await _read(mail, limit=1, max_body_chars=MAILBOX_BODY_CAP_BYTES + 1)
    with pytest.raises(ToolInputError):
        await _read(mail, limit=1, max_body_chars=10)
