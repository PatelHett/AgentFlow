"""Ollama provider (ADR-023): a local model behind the same ``LLMProvider`` interface.

Cost is always zero; token counts come from the response. This module never pulls a model: the
only endpoint it calls is ``/api/chat``. A missing model is reported with the documented manual
command instead.
"""

from __future__ import annotations

import asyncio
import json
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from decimal import Decimal
from typing import Any

import httpx
from pydantic import BaseModel, ConfigDict, Field

from agentflow_llm.errors import (
    LLMConfigurationError,
    LLMInvalidResponseError,
    LLMModelNotFoundError,
    LLMResourceError,
    LLMServerError,
)
from agentflow_llm.models import LLMRequest, LLMResponse, StreamChunk, StructuredResponse, Usage
from agentflow_llm.openai_compatible import translate_status, translate_transport_error
from agentflow_llm.retry import call_with_retry
from agentflow_llm.structured import structured_with_retry

PULL_COMMAND = "docker compose exec ollama ollama pull"
_OOM_MARKERS = ("more system memory", "out of memory", "insufficient memory")


class OllamaConfig(BaseModel):
    model_config = ConfigDict(frozen=True)

    base_url: str = "http://ollama:11434"
    default_model: str = Field(min_length=1)
    timeout_seconds: float = 120.0  # local inference is slow
    max_retries: int = 2  # transient failures (service down, timeout)
    retry_base_delay_seconds: float = 0.5
    malformed_retries: int = 2  # the Agent's max retries (ADR-020)
    max_output_tokens: int = 2048


def _error_text(response: httpx.Response) -> str:
    try:
        body = response.json()
    except ValueError:
        return ""
    return str(body.get("error", "")) if isinstance(body, dict) else ""


class OllamaProvider:
    def __init__(
        self,
        config: OllamaConfig,
        *,
        http_client: httpx.AsyncClient | None = None,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        if not config.base_url.startswith(("http://", "https://")):
            raise LLMConfigurationError("Ollama base URL must start with http:// or https://")
        self._config = config
        self._sleep = sleep
        self._http = http_client or httpx.AsyncClient(
            timeout=httpx.Timeout(config.timeout_seconds), follow_redirects=False
        )
        self._url = config.base_url.rstrip("/") + "/api/chat"

    def __repr__(self) -> str:
        return f"OllamaProvider(base_url={self._config.base_url!r})"

    async def complete(self, request: LLMRequest) -> LLMResponse:
        return await self._complete(request, None)

    async def complete_structured[T: BaseModel](
        self, request: LLMRequest, schema: type[T]
    ) -> StructuredResponse[T]:
        return await structured_with_retry(
            lambda req: self._complete(req, schema.model_json_schema()),
            request,
            schema,
            retries=self._config.malformed_retries,
            embed_schema=False,
        )

    async def stream(self, request: LLMRequest) -> AsyncIterator[StreamChunk]:
        correlation_id = request.correlation_id or uuid.uuid4().hex
        body = self._body(request, None)
        body["stream"] = True

        async def open_stream() -> httpx.Response:
            try:
                response = await self._http.send(
                    self._http.build_request(
                        "POST", self._url, json=body, headers={"X-Request-ID": correlation_id}
                    ),
                    stream=True,
                )
            except Exception as exc:
                raise self._transport_error(exc, correlation_id) from exc
            if response.status_code >= 400:
                await response.aread()
                await response.aclose()
                raise self._status_error(response, request, correlation_id)
            return response

        response = await self._retry(open_stream)
        usage = Usage(prompt_tokens=0, completion_tokens=0, estimated_cost_usd=Decimal(0))
        try:
            async for line in response.aiter_lines():
                if not line.strip():
                    continue
                event = json.loads(line)
                text = (event.get("message") or {}).get("content")
                if text:
                    yield StreamChunk(delta=text, correlation_id=correlation_id)
                if event.get("done"):
                    usage = self._usage(event)
        except (httpx.HTTPError, ValueError, TypeError) as exc:
            raise translate_transport_error(exc, correlation_id) from exc
        finally:
            await response.aclose()
        yield StreamChunk(delta="", usage=usage, correlation_id=correlation_id)

    # -- internals --------------------------------------------------------------------------

    def _model(self, request: LLMRequest) -> str:
        return request.model or self._config.default_model

    def _body(self, request: LLMRequest, response_format: dict[str, Any] | None) -> dict[str, Any]:
        options: dict[str, Any] = {
            "num_predict": request.max_tokens or self._config.max_output_tokens
        }
        if request.temperature is not None:
            options["temperature"] = request.temperature
        body: dict[str, Any] = {
            "model": self._model(request),
            "messages": [{"role": m.role, "content": m.content} for m in request.messages],
            "stream": False,
            "options": options,
        }
        if response_format is not None:
            body["format"] = response_format
        return body

    @staticmethod
    def _usage(event: dict[str, Any]) -> Usage:
        return Usage(
            prompt_tokens=int(event.get("prompt_eval_count") or 0),
            completion_tokens=int(event.get("eval_count") or 0),
            estimated_cost_usd=Decimal(0),
        )

    @staticmethod
    def _transport_error(exc: Exception, correlation_id: str) -> Exception:
        error = translate_transport_error(exc, correlation_id)
        if isinstance(error, LLMServerError):
            return LLMServerError(
                "Local model service is not running; start the local-llm profile",
                correlation_id=correlation_id,
            )
        return error

    @staticmethod
    def _status_error(
        response: httpx.Response, request: LLMRequest, correlation_id: str
    ) -> Exception:
        text = _error_text(response).lower()
        model = request.model or ""
        if response.status_code == 404:
            return LLMModelNotFoundError(
                f"Model {model!r} is not available. Pull it manually: {PULL_COMMAND} {model}",
                model=model,
                correlation_id=correlation_id,
            )
        if any(marker in text for marker in _OOM_MARKERS):
            return LLMResourceError("Model needs more memory", correlation_id=correlation_id)
        return translate_status(response.status_code, correlation_id)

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
        request = request.model_copy(update={"model": self._model(request)})
        body = self._body(request, response_format)

        async def attempt() -> dict[str, Any]:
            try:
                response = await self._http.send(
                    self._http.build_request(
                        "POST", self._url, json=body, headers={"X-Request-ID": correlation_id}
                    )
                )
            except Exception as exc:
                raise self._transport_error(exc, correlation_id) from exc
            if response.status_code >= 400:
                raise self._status_error(response, request, correlation_id)
            try:
                payload = response.json()
            except ValueError as exc:
                raise LLMInvalidResponseError(
                    "Ollama returned a non-JSON body", correlation_id=correlation_id
                ) from exc
            if not isinstance(payload, dict):
                raise LLMInvalidResponseError(
                    "Ollama response was not an object", correlation_id=correlation_id
                )
            return payload

        payload = await self._retry(attempt)
        content = (payload.get("message") or {}).get("content")
        if not isinstance(content, str):
            raise LLMInvalidResponseError(
                "Ollama response contained no content", correlation_id=correlation_id
            )
        return LLMResponse(
            content=content,
            model=str(payload.get("model") or self._model(request)),
            usage=self._usage(payload),
            correlation_id=correlation_id,
        )
