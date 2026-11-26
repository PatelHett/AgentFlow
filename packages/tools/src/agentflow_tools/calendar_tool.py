"""``calendar.lookup``: read-only event lookup through the connector interface."""

import asyncio
import datetime as dt
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from agentflow_integrations import CalendarConnector, ConnectorError, ErrorCode
from agentflow_tools.errors import ToolExecutionError
from agentflow_tools.spec import ToolContext, ToolSpec, narrow


class CalendarLookupInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    start: dt.datetime
    end: dt.datetime
    limit: int = Field(default=20, ge=1, le=50)


class CalendarEventOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    event_id: str
    title: str
    start: str
    end: str
    location: str | None = None
    attendees: list[str] = Field(default_factory=list)
    content_trust: str = "untrusted"


class CalendarLookupOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    events: list[CalendarEventOut]
    count: int


def _aware(value: dt.datetime) -> dt.datetime:
    return value if value.tzinfo else value.replace(tzinfo=dt.UTC)


async def _lookup(context: ToolContext, data: Any) -> BaseModel:  # noqa: ANN401
    data = narrow(data, CalendarLookupInput)
    connection = context.connection
    if connection is None or not isinstance(connection.connector, CalendarConnector):
        raise ToolExecutionError("the connection is not a calendar connection")
    connector, tokens = connection.connector, connection.tokens
    try:
        events = await asyncio.to_thread(
            connector.list_events,
            tokens,
            start=_aware(data.start),
            end=_aware(data.end),
            limit=data.limit,
        )
    except ConnectorError as exc:
        retryable = exc.code in {ErrorCode.UNAVAILABLE, ErrorCode.RATE_LIMITED}
        raise ToolExecutionError(
            f"calendar provider error: {exc.code.value}", retryable=retryable
        ) from None
    out = [
        CalendarEventOut(
            event_id=e.event_id,
            title=e.title,
            start=e.start.isoformat(),
            end=e.end.isoformat(),
            location=e.location,
            attendees=list(e.attendees),
        )
        for e in events
    ]
    return CalendarLookupOutput(events=out, count=len(out))


def calendar_lookup_tool() -> ToolSpec:
    return ToolSpec(
        name="calendar.lookup",
        description="Look up calendar events in a time window (read-only).",
        input_model=CalendarLookupInput,
        output_model=CalendarLookupOutput,
        handler=_lookup,
        timeout_seconds=30,
        connection_kind="calendar",
        side_effects="read",
        private_data=True,  # a person's calendar is Private Data (ADR-031)
    )
