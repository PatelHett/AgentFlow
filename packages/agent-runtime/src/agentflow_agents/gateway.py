from __future__ import annotations

import asyncio
import inspect
from collections.abc import Awaitable, Callable
from typing import Any, Protocol, cast

from pydantic import BaseModel, ConfigDict

from agentflow_agents.models import ToolAuditRecord, ToolCall


class ToolDecision(BaseModel):
    model_config = ConfigDict(frozen=True)

    allowed: bool
    reason: str | None = None


class ToolGateway(Protocol):
    """The only way an agent touches the outside world (implemented by the tool registry, ADR-012).

    The runtime never gives agents file system, shell or network access of their own: every
    side effect goes through ``invoke``, after ``authorize``, and is reported to ``audit``.
    """

    async def authorize(self, agent: str, call: ToolCall) -> ToolDecision: ...

    async def invoke(self, agent: str, call: ToolCall) -> dict[str, Any]: ...

    async def audit(self, agent: str, record: ToolAuditRecord) -> None: ...


# Async handlers run on the event loop. Synchronous handlers run in a worker thread, so a blocking
# one cannot stop the runtime's timeouts from firing (the thread itself cannot be killed).
ToolHandler = Callable[[dict[str, Any]], Awaitable[dict[str, Any]] | dict[str, Any]]


class FakeToolGateway:
    """In-memory ToolGateway for tests: registered handlers, optional denials, an audit log."""

    def __init__(self) -> None:
        self._handlers: dict[str, ToolHandler] = {}
        self._denied: dict[str, str] = {}
        self.invocations: list[ToolCall] = []
        self.audit_log: list[ToolAuditRecord] = []

    def register(self, name: str, handler: ToolHandler) -> None:
        self._handlers[name] = handler

    def deny(self, name: str, *, reason: str = "denied by policy") -> None:
        self._denied[name] = reason

    async def authorize(self, agent: str, call: ToolCall) -> ToolDecision:
        if call.tool not in self._handlers:
            return ToolDecision(allowed=False, reason="tool is not registered")
        if call.tool in self._denied:
            return ToolDecision(allowed=False, reason=self._denied[call.tool])
        return ToolDecision(allowed=True)

    async def invoke(self, agent: str, call: ToolCall) -> dict[str, Any]:
        self.invocations.append(call)
        handler = self._handlers[call.tool]
        if inspect.iscoroutinefunction(handler):
            return cast("dict[str, Any]", await handler(call.arguments))
        result = await asyncio.to_thread(handler, call.arguments)
        if inspect.isawaitable(result):
            return await result
        return cast("dict[str, Any]", result)

    async def audit(self, agent: str, record: ToolAuditRecord) -> None:
        self.audit_log.append(record)
