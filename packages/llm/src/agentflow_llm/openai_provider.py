from __future__ import annotations

import asyncio
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from typing import cast

import httpx
import openai
from openai import AsyncOpenAI, Omit, omit
from openai.types.chat import ChatCompletion, ChatCompletionChunk, ChatCompletionMessageParam
from openai.types.shared_params import ResponseFormatJSONSchema
from pydantic import BaseModel

from agentflow_llm.errors import (
    LLMClientError,
    LLMConfigurationError,
    LLMError,
    LLMInvalidResponseError,
    LLMRateLimitError,
    LLMServerError,
    LLMTimeoutError,
)
from agentflow_llm.models import (
    LLMRequest,
    LLMResponse,
    StreamChunk,
    StructuredResponse,
    Usage,
)
from agentflow_llm.pricing import estimate_cost_usd
from agentflow_llm.retry import call_with_retry
from agentflow_llm.settings import OpenAISettings
from agentflow_llm.structured import parse_structured


def _to_usage(model: str, prompt_tokens: int, completion_tokens: int) -> Usage:
    return Usage(
        prompt_tokens=prompt_tokens,
        completion_tokens=completion_tokens,
        estimated_cost_usd=estimate_cost_usd(model, prompt_tokens, completion_tokens),
    )


def _translate(exc: Exception, correlation_id: str) -> LLMError:
    """Map an OpenAI SDK/transport failure to the provider-independent error hierarchy.

    Messages are deliberately generic: SDK errors can echo request details, so only the status
    code and correlation id are exposed.
    """
    if isinstance(exc, openai.APITimeoutError):
        return LLMTimeoutError("OpenAI request timed out", correlation_id=correlation_id)
    if isinstance(exc, openai.APIConnectionError):
        return LLMServerError("Could not reach OpenAI", correlation_id=correlation_id)
    if isinstance(exc, openai.RateLimitError):
        return LLMRateLimitError("OpenAI rate limit exceeded", correlation_id=correlation_id)
    if isinstance(exc, openai.APIStatusError):
        if exc.status_code >= 500:
            return LLMServerError(
                f"OpenAI server error ({exc.status_code})", correlation_id=correlation_id
            )
        return LLMClientError(
            f"OpenAI rejected the request ({exc.status_code})",
            status_code=exc.status_code,
            correlation_id=correlation_id,
        )
    return LLMInvalidResponseError(
        f"Malformed response from OpenAI ({type(exc).__name__})", correlation_id=correlation_id
    )


def _opt[V](value: V | None) -> V | Omit:
    return omit if value is None else value


def _messages(request: LLMRequest) -> list[ChatCompletionMessageParam]:
    return [
        cast(ChatCompletionMessageParam, {"role": m.role, "content": m.content})
        for m in request.messages
    ]


class OpenAIProvider:
    def __init__(
        self,
        settings: OpenAISettings,
        *,
        http_client: httpx.AsyncClient | None = None,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        self._settings = settings
        self._sleep = sleep
        if settings.openai_api_key is None:
            raise LLMConfigurationError("AGENTFLOW_OPENAI_API_KEY is not set")
        self._client = AsyncOpenAI(
            api_key=settings.openai_api_key.get_secret_value(),
            base_url=settings.openai_base_url,
            timeout=settings.llm_timeout_seconds,
            max_retries=0,  # retries are owned by this provider (see retry.py)
            http_client=http_client,
        )

    async def complete(self, request: LLMRequest) -> LLMResponse:
        return await self._complete(request, response_format=None)

    async def complete_structured[T: BaseModel](
        self, request: LLMRequest, schema: type[T]
    ) -> StructuredResponse[T]:
        response_format: ResponseFormatJSONSchema = {
            "type": "json_schema",
            "json_schema": {
                "name": schema.__name__,
                "schema": schema.model_json_schema(),
                "strict": False,
            },
        }
        return parse_structured(await self._complete(request, response_format), schema)

    async def stream(self, request: LLMRequest) -> AsyncIterator[StreamChunk]:
        correlation_id = request.correlation_id or uuid.uuid4().hex

        async def open_stream() -> openai.AsyncStream[ChatCompletionChunk]:
            try:
                return await self._client.chat.completions.create(
                    model=request.model or self._settings.llm_model,
                    messages=_messages(request),
                    extra_headers={"X-Request-ID": correlation_id},
                    temperature=_opt(request.temperature),
                    max_tokens=_opt(request.max_tokens),
                    stream=True,
                    stream_options={"include_usage": True},
                )
            except Exception as exc:
                raise _translate(exc, correlation_id) from exc

        # Only opening the stream is retried; once chunks flow, a retry would duplicate text.
        stream = await self._retry(open_stream)
        try:
            async for chunk in stream:
                if chunk.usage is not None:
                    yield StreamChunk(
                        delta="",
                        usage=_to_usage(
                            chunk.model, chunk.usage.prompt_tokens, chunk.usage.completion_tokens
                        ),
                        correlation_id=correlation_id,
                    )
                elif chunk.choices and chunk.choices[0].delta.content:
                    yield StreamChunk(
                        delta=chunk.choices[0].delta.content, correlation_id=correlation_id
                    )
        except Exception as exc:
            raise _translate(exc, correlation_id) from exc

    async def _retry[R](self, call: Callable[[], Awaitable[R]]) -> R:
        return await call_with_retry(
            call,
            max_retries=self._settings.llm_max_retries,
            base_delay_seconds=self._settings.llm_retry_base_delay_seconds,
            sleep=self._sleep,
        )

    async def _complete(
        self, request: LLMRequest, response_format: ResponseFormatJSONSchema | None
    ) -> LLMResponse:
        correlation_id = request.correlation_id or uuid.uuid4().hex

        async def attempt() -> ChatCompletion:
            try:
                completion = await self._client.chat.completions.create(
                    model=request.model or self._settings.llm_model,
                    messages=_messages(request),
                    extra_headers={"X-Request-ID": correlation_id},
                    temperature=_opt(request.temperature),
                    max_tokens=_opt(request.max_tokens),
                    response_format=_opt(response_format),
                )
            except Exception as exc:
                raise _translate(exc, correlation_id) from exc
            if not isinstance(completion, ChatCompletion) or not completion.choices:
                raise LLMInvalidResponseError(
                    "OpenAI response contained no choices", correlation_id=correlation_id
                )
            return completion

        completion = await self._retry(attempt)
        content = completion.choices[0].message.content
        if content is None:
            raise LLMInvalidResponseError(
                "OpenAI response contained no content", correlation_id=correlation_id
            )
        usage = completion.usage
        return LLMResponse(
            content=content,
            model=completion.model,
            usage=_to_usage(completion.model, usage.prompt_tokens, usage.completion_tokens)
            if usage
            else Usage(prompt_tokens=0, completion_tokens=0),
            correlation_id=correlation_id,
        )
