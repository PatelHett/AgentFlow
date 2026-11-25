from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Protocol

from pydantic import BaseModel

from agentflow_llm.models import LLMRequest, LLMResponse, StreamChunk, StructuredResponse


class LLMProvider(Protocol):
    """The seam business code depends on. Implementations: OpenAIProvider, MockProvider."""

    async def complete(self, request: LLMRequest) -> LLMResponse: ...

    async def complete_structured[T: BaseModel](
        self, request: LLMRequest, schema: type[T]
    ) -> StructuredResponse[T]:
        """Complete and validate the JSON output against ``schema``.

        Raises LLMStructuredOutputError when the output does not validate.
        """
        ...

    def stream(self, request: LLMRequest) -> AsyncIterator[StreamChunk]:
        """Yield text deltas; the last chunk carries the token usage."""
        ...
