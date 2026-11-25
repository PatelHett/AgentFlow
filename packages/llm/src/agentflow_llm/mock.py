from __future__ import annotations

import uuid
from collections import deque
from collections.abc import AsyncIterator
from decimal import Decimal

from pydantic import BaseModel

from agentflow_llm.models import (
    LLMRequest,
    LLMResponse,
    StreamChunk,
    StructuredResponse,
    Usage,
)
from agentflow_llm.structured import parse_structured


class MockProvider:
    """Deterministic scripted provider for tests. Never touches the network.

    Script replies with ``enqueue`` / ``enqueue_stream`` / ``enqueue_error``; each call to
    ``complete``, ``complete_structured`` or ``stream`` consumes one scripted item in order.
    Every request is recorded in ``requests``.
    """

    def __init__(self, model: str = "mock-model") -> None:
        self._model = model
        self._scripted: deque[tuple[list[str], Usage] | Exception] = deque()
        self.requests: list[LLMRequest] = []

    def enqueue(self, text: str, *, prompt_tokens: int = 0, completion_tokens: int = 0) -> None:
        self.enqueue_stream(
            [text], prompt_tokens=prompt_tokens, completion_tokens=completion_tokens
        )

    def enqueue_stream(
        self, deltas: list[str], *, prompt_tokens: int = 0, completion_tokens: int = 0
    ) -> None:
        usage = Usage(
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            estimated_cost_usd=Decimal(0),
        )
        self._scripted.append((deltas, usage))

    def enqueue_error(self, error: Exception) -> None:
        self._scripted.append(error)

    def _next(self, request: LLMRequest) -> tuple[list[str], Usage, str]:
        self.requests.append(request)
        scripted = self._scripted.popleft()
        if isinstance(scripted, Exception):
            raise scripted
        deltas, usage = scripted
        return deltas, usage, request.correlation_id or uuid.uuid4().hex

    async def complete(self, request: LLMRequest) -> LLMResponse:
        deltas, usage, correlation_id = self._next(request)
        return LLMResponse(
            content="".join(deltas),
            model=request.model or self._model,
            usage=usage,
            correlation_id=correlation_id,
        )

    async def complete_structured[T: BaseModel](
        self, request: LLMRequest, schema: type[T]
    ) -> StructuredResponse[T]:
        return parse_structured(await self.complete(request), schema)

    async def stream(self, request: LLMRequest) -> AsyncIterator[StreamChunk]:
        deltas, usage, correlation_id = self._next(request)
        for delta in deltas:
            yield StreamChunk(delta=delta, correlation_id=correlation_id)
        yield StreamChunk(delta="", usage=usage, correlation_id=correlation_id)
