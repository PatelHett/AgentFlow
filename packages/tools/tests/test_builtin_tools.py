"""Seam 1 (built-in tools): the initial tools work through the registry with typed schemas."""

import datetime as dt
from typing import Any

import pytest
from tool_support import ORG_A, builtin_rig, utc

from agentflow_integrations import CalendarEvent, MockCalendarConnector, MockMailConnector
from agentflow_llm import MockProvider
from agentflow_tools import ToolInputError, ToolPermissionError
from agentflow_tools.builtin import BUILTIN_TOOL_NAMES

pytestmark = pytest.mark.anyio


def test_the_initial_tool_set_is_registered() -> None:
    rig = builtin_rig()

    assert set(BUILTIN_TOOL_NAMES) == {
        "http.request",
        "web.fetch",
        "text.transform",
        "json.extract",
        "email.search",
        "mailbox.read",
        "email.summarize",
        "calendar.lookup",
        "web.search",
        "memory.read",
        "memory.list",
        "memory.write",
        "memory.delete",
    }
    assert rig.registry.names() == sorted(BUILTIN_TOOL_NAMES)
    assert not any("shell" in name or "exec" in name for name in rig.registry.names())


@pytest.mark.parametrize(
    ("operation", "text", "expected"),
    [
        ("uppercase", "Hello", "HELLO"),
        ("lowercase", "Hello", "hello"),
        ("trim", "  hi  ", "hi"),
        ("word_count", "one two  three", "3"),
    ],
)
async def test_text_transform(operation: str, text: str, expected: str) -> None:
    rig = builtin_rig()

    result = await rig.runner.run(
        rig.request("text.transform", {"text": text, "operation": operation})
    )

    assert result == {"text": expected}


async def test_text_transform_truncates_and_rejects_unknown_operations() -> None:
    rig = builtin_rig()

    short = await rig.runner.run(
        rig.request(
            "text.transform", {"text": "abcdefghij", "operation": "truncate", "max_length": 4}
        )
    )
    with pytest.raises(ToolInputError):
        await rig.runner.run(rig.request("text.transform", {"text": "x", "operation": "run_shell"}))

    assert short == {"text": "abcd"}


@pytest.mark.parametrize(
    ("data", "path", "found", "value"),
    [
        ({"a": {"b": [10, {"c": "deep"}]}}, "a.b[1].c", True, "deep"),
        ({"a": {"b": [10, 20]}}, "a.b[0]", True, 10),
        ({"a": 1}, "a.missing", False, None),
        ({"a": [1]}, "a[5]", False, None),
        ({"a": 1}, "", True, {"a": 1}),
    ],
)
async def test_json_extract(data: dict[str, Any], path: str, found: bool, value: object) -> None:
    rig = builtin_rig()

    result = await rig.runner.run(rig.request("json.extract", {"data": data, "path": path}))

    assert result == {"found": found, "value": value}


async def test_json_extract_rejects_unsafe_paths() -> None:
    rig = builtin_rig()

    with pytest.raises(ToolInputError):
        await rig.runner.run(rig.request("json.extract", {"data": {}, "path": "__class__.__mro__"}))


async def test_email_search_returns_the_n_newest_unread_messages_with_untrusted_marker() -> None:
    mail = MockMailConnector(newest_first=True)
    for n in range(1, 9):
        mail.add_message(f"m{n}", text=f"body {n}", subject=f"Subject {n}")
    mail.add_message("read", unread=False, text="already read")
    rig = builtin_rig(mail=mail)

    result = await rig.runner.run(rig.request("email.search", {"limit": 5}, connection_id="mail-1"))

    assert [m["message_id"] for m in result["messages"]] == ["m8", "m7", "m6", "m5", "m4"]
    assert result["count"] == 5
    first = result["messages"][0]
    assert first["subject"] == "Subject 8"
    assert first["body_text"] == "body 8"
    assert first["content_trust"] == "untrusted"


async def test_email_search_sorts_by_date_even_if_the_connector_does_not() -> None:
    mail = MockMailConnector()  # insertion order, like a connector that does not sort
    mail.add_message("old", date=utc(2030, 1, 1))
    mail.add_message("new", date=utc(2030, 1, 3))
    mail.add_message("mid", date=utc(2030, 1, 2))
    rig = builtin_rig(mail=mail)

    result = await rig.runner.run(rig.request("email.search", {"limit": 3}, connection_id="mail-1"))

    assert [m["message_id"] for m in result["messages"]] == ["new", "mid", "old"]


async def test_email_search_truncates_long_bodies() -> None:
    mail = MockMailConnector()
    mail.add_message("m1", text="x" * 50_000)
    rig = builtin_rig(mail=mail)

    result = await rig.runner.run(
        rig.request("email.search", {"limit": 1, "max_body_chars": 200}, connection_id="mail-1")
    )

    assert len(result["messages"][0]["body_text"]) == 200


async def test_calendar_lookup_returns_events_in_the_window() -> None:
    calendar = MockCalendarConnector()
    calendar.add_event(CalendarEvent("e1", "Standup", utc(2030, 1, 1, 9), utc(2030, 1, 1, 10)))
    calendar.add_event(CalendarEvent("e2", "Later", utc(2030, 2, 1, 9), utc(2030, 2, 1, 10)))
    rig = builtin_rig(calendar=calendar)

    result = await rig.runner.run(
        rig.request(
            "calendar.lookup",
            {"start": "2030-01-01T00:00:00Z", "end": "2030-01-31T00:00:00Z"},
            connection_id="cal-1",
        )
    )

    assert [e["title"] for e in result["events"]] == ["Standup"]


async def test_summarize_returns_one_summary_per_email() -> None:
    llm = MockProvider()
    llm.enqueue('{"summary": "First is about invoices."}')
    llm.enqueue('{"summary": "Second is a meeting invite."}')
    rig = builtin_rig(llm=llm)
    emails = [
        {"message_id": "m1", "sender": "a@x.org", "subject": "Invoice", "body_text": "pay up"},
        {"message_id": "m2", "sender": "b@x.org", "subject": "Meet", "body_text": "lunch?"},
    ]

    result = await rig.runner.run(rig.request("email.summarize", {"messages": emails}))

    assert result["summaries"] == [
        {"message_id": "m1", "subject": "Invoice", "summary": "First is about invoices."},
        {"message_id": "m2", "subject": "Meet", "summary": "Second is a meeting invite."},
    ]
    assert result["count"] == 2


async def test_tools_not_granted_to_the_organization_stay_unavailable() -> None:
    rig = builtin_rig(granted={ORG_A: {"text.transform"}})

    with pytest.raises(ToolPermissionError):
        await rig.runner.run(rig.request("json.extract", {"data": {}, "path": "a"}))


def test_every_tool_exposes_json_schemas_and_flags() -> None:
    rig = builtin_rig()

    by_name = {d.name: d for d in rig.registry.describe_all()}

    assert by_name["email.search"].connection_kind == "mail"
    assert "gmail" in by_name["email.search"].connection_providers
    assert by_name["calendar.lookup"].connection_kind == "calendar"
    assert by_name["text.transform"].connection_kind is None
    assert by_name["http.request"].idempotent is True
    assert by_name["email.search"].input_schema["properties"]["limit"]["default"] == 5
    assert dt.timedelta(seconds=by_name["email.summarize"].timeout_seconds) > dt.timedelta(0)


async def test_one_summarize_call_is_capped_at_ten_model_calls() -> None:
    llm = MockProvider()
    rig = builtin_rig(llm=llm)
    emails = [{"message_id": f"m{n}", "body_text": "hello"} for n in range(11)]

    with pytest.raises(ToolInputError):
        await rig.runner.run(rig.request("email.summarize", {"messages": emails}))

    assert llm.requests == []  # refused before any model call is paid for


async def test_summarize_reports_the_usage_of_its_model_calls() -> None:
    llm = MockProvider()
    llm.enqueue('{"summary": "a"}', prompt_tokens=100, completion_tokens=7)
    llm.enqueue('{"summary": "b"}', prompt_tokens=200, completion_tokens=9)
    rig = builtin_rig(llm=llm)
    emails = [{"message_id": f"m{n}", "body_text": "hello"} for n in (1, 2)]

    run = await rig.runner.run_metered(rig.request("email.summarize", {"messages": emails}))

    usage = run.usage
    assert (usage.llm_calls, usage.prompt_tokens, usage.completion_tokens) == (2, 300, 16)
    assert len(usage.correlation_ids) == 2
