"""Test harnesses that let one contract suite drive both the mock and the OpenAI provider.

The OpenAI harness fakes the HTTP layer with ``httpx.MockTransport``; no network or API key is
ever used.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any, Protocol

import httpx

from agentflow_llm import (
    LLMProvider,
    MockProvider,
    OpenAICompatibleConfig,
    OpenAICompatibleProvider,
    OllamaConfig,
    OllamaProvider,
    OpenAIProvider,
    OpenAISettings,
)


class Harness(Protocol):
    @property
    def provider(self) -> LLMProvider: ...

    def respond_with(
        self, text: str, *, prompt_tokens: int = 7, completion_tokens: int = 3
    ) -> None:
        """Make the next completion return ``text`` and report the given token usage."""

    def stream_with(
        self, deltas: list[str], *, prompt_tokens: int = 7, completion_tokens: int = 3
    ) -> None:
        """Make the next streamed completion emit ``deltas`` then report the token usage."""


class MockHarness:
    def __init__(self) -> None:
        self.provider: MockProvider = MockProvider()

    def respond_with(
        self, text: str, *, prompt_tokens: int = 7, completion_tokens: int = 3
    ) -> None:
        self.provider.enqueue(
            text, prompt_tokens=prompt_tokens, completion_tokens=completion_tokens
        )

    def stream_with(
        self, deltas: list[str], *, prompt_tokens: int = 7, completion_tokens: int = 3
    ) -> None:
        self.provider.enqueue_stream(
            deltas, prompt_tokens=prompt_tokens, completion_tokens=completion_tokens
        )


def sse_body(
    deltas: list[str], prompt_tokens: int, completion_tokens: int, model: str = "gpt-4o-mini"
) -> bytes:
    def event(payload: dict[str, Any]) -> str:
        return f"data: {json.dumps(payload)}\n\n"

    base = {"id": "chatcmpl-test", "object": "chat.completion.chunk", "created": 0, "model": model}
    events = [
        event(
            {
                **base,
                "choices": [{"index": 0, "delta": {"content": d}, "finish_reason": None}],
            }
        )
        for d in deltas
    ]
    events.append(
        event(
            {
                **base,
                "choices": [],
                "usage": {
                    "prompt_tokens": prompt_tokens,
                    "completion_tokens": completion_tokens,
                    "total_tokens": prompt_tokens + completion_tokens,
                },
            }
        )
    )
    events.append("data: [DONE]\n\n")
    return "".join(events).encode()


def completion_body(
    text: str, prompt_tokens: int, completion_tokens: int, model: str = "gpt-4o-mini"
) -> dict[str, Any]:
    return {
        "id": "chatcmpl-test",
        "object": "chat.completion",
        "created": 0,
        "model": model,
        "choices": [
            {
                "index": 0,
                "message": {"role": "assistant", "content": text},
                "finish_reason": "stop",
            }
        ],
        "usage": {
            "prompt_tokens": prompt_tokens,
            "completion_tokens": completion_tokens,
            "total_tokens": prompt_tokens + completion_tokens,
        },
    }


class OpenAIHarness:
    """Scripts HTTP responses; records every request the OpenAI SDK sends."""

    def __init__(self) -> None:
        self.requests: list[httpx.Request] = []
        self._responses: list[Callable[[httpx.Request], httpx.Response]] = []
        self.sleeps: list[float] = []

        async def fake_sleep(seconds: float) -> None:
            self.sleeps.append(seconds)

        self.settings = OpenAISettings(_env_file=None, openai_api_key="sk-test-secret")
        self.provider: OpenAIProvider = OpenAIProvider(
            self.settings,
            http_client=httpx.AsyncClient(transport=httpx.MockTransport(self._handle)),
            sleep=fake_sleep,
        )

    def _handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        return self._responses.pop(0)(request)

    def stream_with(
        self, deltas: list[str], *, prompt_tokens: int = 7, completion_tokens: int = 3
    ) -> None:
        body = sse_body(deltas, prompt_tokens, completion_tokens)
        self.enqueue_response(
            lambda _r: httpx.Response(
                200, content=body, headers={"content-type": "text/event-stream"}
            )
        )

    def enqueue_response(self, make: Callable[[httpx.Request], httpx.Response]) -> None:
        self._responses.append(make)

    def respond_with(
        self,
        text: str,
        *,
        prompt_tokens: int = 7,
        completion_tokens: int = 3,
        model: str = "gpt-4o-mini",
    ) -> None:
        body = completion_body(text, prompt_tokens, completion_tokens, model)
        self.enqueue_response(lambda _r: httpx.Response(200, content=json.dumps(body)))


class CompatHarness(OpenAIHarness):
    """Same scripted HTTP layer, but driving the OpenAI-compatible provider (a router such as
    Groq or OpenRouter). Records every request; never touches the network."""

    def __init__(self, **config: Any) -> None:  # noqa: ANN401 - forwarded to the config model
        self.requests = []
        self._responses = []
        self.sleeps = []

        async def fake_sleep(seconds: float) -> None:
            self.sleeps.append(seconds)

        self.config = OpenAICompatibleConfig(
            base_url="https://router.example/v1",
            api_key="gsk-test-secret",
            default_model="gpt-4o-mini",
            **config,
        )
        self.provider = OpenAICompatibleProvider(  # type: ignore[assignment]
            self.config,
            http_client=httpx.AsyncClient(transport=httpx.MockTransport(self._handle)),
            sleep=fake_sleep,
        )


def ollama_body(text: str, prompt_tokens: int, completion_tokens: int) -> dict[str, Any]:
    return {
        "model": "llama3.1:8b",
        "message": {"role": "assistant", "content": text},
        "done": True,
        "prompt_eval_count": prompt_tokens,
        "eval_count": completion_tokens,
    }


def ollama_ndjson(deltas: list[str], prompt_tokens: int, completion_tokens: int) -> bytes:
    lines = [
        {"model": "llama3.1:8b", "message": {"role": "assistant", "content": d}, "done": False}
        for d in deltas
    ]
    lines.append(
        {
            "model": "llama3.1:8b",
            "message": {"role": "assistant", "content": ""},
            "done": True,
            "prompt_eval_count": prompt_tokens,
            "eval_count": completion_tokens,
        }
    )
    return ("\n".join(json.dumps(line) for line in lines) + "\n").encode()


class OllamaHarness(OpenAIHarness):
    """A fake Ollama server (httpx MockTransport). Nothing is pulled; nothing leaves the test."""

    def __init__(self, **config: Any) -> None:  # noqa: ANN401 - forwarded to the config model
        self.requests = []
        self._responses = []
        self.sleeps = []

        async def fake_sleep(seconds: float) -> None:
            self.sleeps.append(seconds)

        self.config = OllamaConfig(
            base_url="http://ollama:11434", default_model="llama3.1:8b", **config
        )
        self.provider = OllamaProvider(  # type: ignore[assignment]
            self.config,
            http_client=httpx.AsyncClient(transport=httpx.MockTransport(self._handle)),
            sleep=fake_sleep,
        )

    def respond_with(  # type: ignore[override]
        self, text: str, *, prompt_tokens: int = 7, completion_tokens: int = 3, **_: Any
    ) -> None:
        body = ollama_body(text, prompt_tokens, completion_tokens)
        self.enqueue_response(lambda _r: httpx.Response(200, json=body))

    def stream_with(
        self, deltas: list[str], *, prompt_tokens: int = 7, completion_tokens: int = 3
    ) -> None:
        body = ollama_ndjson(deltas, prompt_tokens, completion_tokens)
        self.enqueue_response(lambda _r: httpx.Response(200, content=body))
