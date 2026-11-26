"""A provider for any OpenAI-compatible chat-completions service (Groq, OpenRouter, vLLM, ...).

It speaks the wire format over plain httpx so the base URL, extra headers and the structured
output mode are fully configurable. The API key is a SecretStr: it is only ever placed in the
``Authorization`` header of the outgoing request and never appears in a repr, log or error.
"""

from __future__ import annotations

import asyncio
import json
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from decimal import Decimal
from typing import Any, Literal

import httpx
from pydantic import BaseModel, ConfigDict, Field, SecretStr

from agentflow_llm.errors import (
    LLMClientError,
    LLMConfigurationError,
    LLMError,
    LLMInvalidResponseError,
    LLMRateLimitError,
    LLMServerError,
    LLMTimeoutError,
)
from agentflow_llm.models import LLMRequest, LLMResponse, StreamChunk, StructuredResponse, Usage
from agentflow_llm.pricing import estimate_cost_usd
from agentflow_llm.retry import call_with_retry
from agentflow_llm.structured import structured_with_retry


class OpenAICompatibleConfig(BaseModel):
    """Everything needed to talk to one OpenAI-compatible endpoint."""

    model_config = ConfigDict(frozen=True)

    base_url: str = Field(min_length=1)  # e.g. https://api.groq.com/openai/v1
    api_key: SecretStr | None = None  # None: keyless gateways (a local vLLM)
    default_model: str = Field(min_length=1)
    # Extra request headers (OpenRouter's HTTP-Referer / X-Title). Kept out of reprs: a gateway
    # might need a secret header.
    extra_headers: dict[str, str] = Field(default_factory=dict, repr=False)
    timeout_seconds: float = 30.0
    max_retries: int = 2
    retry_base_delay_seconds: float = 0.5
    # json_schema: send the schema (needs server support). json_object: "JSON mode" plus the
    # schema in an instruction, the widest-supported option. Output is validated locally either way.
    structured_mode: Literal["json_schema", "json_object"] = "json_object"
    structured_retries: int = 1  # re-asks after output that fails local validation


def translate_status(status: int, correlation_id: str) -> LLMError:
    if status == 429:
        return LLMRateLimitError("LLM provider rate limit exceeded", correlation_id=correlation_id)
    if status >= 500:
        return LLMServerError(
            f"LLM provider server error ({status})", correlation_id=correlation_id
        )
    return LLMClientError(
        f"LLM provider rejected the request ({status})",
        status_code=status,
        correlation_id=correlation_id,
    )


def translate_transport_error(exc: Exception, correlation_id: str) -> LLMError:
    """Map an httpx failure to the provider-independent hierarchy. Messages stay generic: they
    must never echo URLs with credentials, headers or bodies."""
    if isinstance(exc, httpx.TimeoutException):
        return LLMTimeoutError("LLM request timed out", correlation_id=correlation_id)
    if isinstance(exc, httpx.TransportError):
        return LLMServerError("Could not reach the LLM provider", correlation_id=correlation_id)
    return LLMInvalidResponseError(
        f"Malformed response from the LLM provider ({type(exc).__name__})",
        correlation_id=correlation_id,
    )


def usage_for(model: str, prompt_tokens: int, completion_tokens: int) -> Usage:
    cost = estimate_cost_usd(model, prompt_tokens, completion_tokens)
    if cost is None and model.endswith(":free"):  # OpenRouter's free tier
        cost = Decimal(0)
    return Usage(
        prompt_tokens=prompt_tokens, completion_tokens=completion_tokens, estimated_cost_usd=cost
    )


class OpenAICompatibleProvider:
    def __init__(
        self,
        config: OpenAICompatibleConfig,
        *,
        http_client: httpx.AsyncClient | None = None,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        if not config.base_url.startswith(("http://", "https://")):
            raise LLMConfigurationError("LLM base URL must start with http:// or https://")
        self._config = config
        self._sleep = sleep
        self._http = http_client or httpx.AsyncClient(
            timeout=httpx.Timeout(config.timeout_seconds), follow_redirects=False
        )
        self._url = config.base_url.rstrip("/") + "/chat/completions"

    def __repr__(self) -> str:
        return f"OpenAICompatibleProvider(base_url={self._config.base_url!r})"

    # -- public interface -------------------------------------------------------------------

    async def complete(self, request: LLMRequest) -> LLMResponse:
        return await self._complete(request, None)

    async def complete_structured[T: BaseModel](
        self, request: LLMRequest, schema: type[T]
    ) -> StructuredResponse[T]:
        response_format: dict[str, Any]
        if self._config.structured_mode == "json_schema":
            response_format = {
                "type": "json_schema",
                "json_schema": {
                    "name": schema.__name__,
                    "schema": schema.model_json_schema(),
                    "strict": False,
                },
            }
        else:
            response_format = {"type": "json_object"}
        return await structured_with_retry(
            lambda req: self._complete(req, response_format),
            request,
            schema,
            retries=self._config.structured_retries,
            embed_schema=self._config.structured_mode == "json_object",
        )

    async def stream(self, request: LLMRequest) -> AsyncIterator[StreamChunk]:
        correlation_id = request.correlation_id or uuid.uuid4().hex
        body = self._body(request)
        body["stream"] = True
        body["stream_options"] = {"include_usage": True}

        async def open_stream() -> httpx.Response:
            try:
                response = await self._http.send(
                    self._http_request(body, correlation_id), stream=True
                )
            except Exception as exc:
                raise translate_transport_error(exc, correlation_id) from exc
            if response.status_code >= 400:
                await response.aclose()
                raise translate_status(response.status_code, correlation_id)
            return response

        # Only opening the stream is retried; once chunks flow a retry would duplicate text.
        response = await self._retry(open_stream)
        usage: Usage | None = None
        try:
            async for line in response.aiter_lines():
                if not line.startswith("data:"):
                    continue
                data = line[5:].strip()
                if data == "[DONE]":
                    break
                event = json.loads(data)
                if event.get("usage"):
                    usage = usage_for(
                        str(event.get("model") or self._model(request)),
                        int(event["usage"]["prompt_tokens"]),
                        int(event["usage"]["completion_tokens"]),
                    )
                for choice in event.get("choices") or []:
                    text = (choice.get("delta") or {}).get("content")
                    if text:
                        yield StreamChunk(delta=text, correlation_id=correlation_id)
        except (httpx.HTTPError, ValueError, KeyError, TypeError) as exc:
            raise translate_transport_error(exc, correlation_id) from exc
        finally:
            await response.aclose()
        yield StreamChunk(
            delta="",
            usage=usage or Usage(prompt_tokens=0, completion_tokens=0),
            correlation_id=correlation_id,
        )

    # -- internals --------------------------------------------------------------------------

    def _model(self, request: LLMRequest) -> str:
        return request.model or self._config.default_model

    def _body(self, request: LLMRequest) -> dict[str, Any]:
        body: dict[str, Any] = {
            "model": self._model(request),
            "messages": [{"role": m.role, "content": m.content} for m in request.messages],
        }
        if request.temperature is not None:
            body["temperature"] = request.temperature
        if request.max_tokens is not None:
            body["max_tokens"] = request.max_tokens
        return body

    def _http_request(self, body: dict[str, Any], correlation_id: str) -> httpx.Request:
        headers = {**self._config.extra_headers, "X-Request-ID": correlation_id}
        if self._config.api_key is not None:
            headers["Authorization"] = f"Bearer {self._config.api_key.get_secret_value()}"
        return self._http.build_request("POST", self._url, json=body, headers=headers)

    async def _retry[R](self, call: Callable[[], Awaitable[R]]) -> R:
        return await call_with_retry(
            call,
            max_retries=self._config.max_retries,
            base_delay_seconds=self._config.retry_base_delay_seconds,
            sleep=self._sleep,
        )

    async def _complete(
        self, request: LLMRequest, response_format: dict[str, Any] | None
    ) -> LLMResponse:
        correlation_id = request.correlation_id or uuid.uuid4().hex
        body = self._body(request)
        if response_format is not None:
            body["response_format"] = response_format

        async def attempt() -> dict[str, Any]:
            try:
                response = await self._http.send(self._http_request(body, correlation_id))
            except Exception as exc:
                raise translate_transport_error(exc, correlation_id) from exc
            if response.status_code >= 400:
                raise translate_status(response.status_code, correlation_id)
            try:
                payload = response.json()
            except ValueError as exc:
                raise LLMInvalidResponseError(
                    "LLM provider returned a non-JSON body", correlation_id=correlation_id
                ) from exc
            if not isinstance(payload, dict) or not payload.get("choices"):
                raise LLMInvalidResponseError(
                    "LLM response contained no choices", correlation_id=correlation_id
                )
            return payload

        payload = await self._retry(attempt)
        try:
            content = payload["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError):
            content = None
        if not isinstance(content, str):
            raise LLMInvalidResponseError(
                "LLM response contained no content", correlation_id=correlation_id
            )
        model = str(payload.get("model") or self._model(request))
        reported = payload.get("usage") or {}
        usage = (
            usage_for(model, int(reported["prompt_tokens"]), int(reported["completion_tokens"]))
            if "prompt_tokens" in reported and "completion_tokens" in reported
            else Usage(prompt_tokens=0, completion_tokens=0)
        )
        return LLMResponse(content=content, model=model, usage=usage, correlation_id=correlation_id)
