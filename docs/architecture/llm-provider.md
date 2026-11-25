# LLM provider abstraction (ADR-008)

Shared uv workspace package `packages/llm` (import name `agentflow_llm`). Both `apps/api` (ADR-009 generator) and `apps/worker` (ADR-010 agent runtime) depend on it; neither imports the other. An import-linter contract forbids `agentflow_llm` from importing `app` or `worker`. The package is not wired into either app yet (no consumer exists before ADR-009/010).

## Interface

```python
class LLMProvider(Protocol):
    async def complete(self, request: LLMRequest) -> LLMResponse: ...
    async def complete_structured[T: BaseModel](self, request, schema: type[T]) -> StructuredResponse[T]: ...
    def stream(self, request: LLMRequest) -> AsyncIterator[StreamChunk]: ...
```

- `LLMRequest`: messages, optional `model`, `temperature`, `max_tokens`, `correlation_id`.
- `LLMResponse`: content, model, `Usage` (prompt/completion/total tokens, `estimated_cost_usd`), correlation id.
- `StreamChunk`: text delta plus correlation id; the final chunk has an empty delta and carries the usage.
- Structured output: the caller passes a pydantic model; the OpenAI provider sends it as a `json_schema` response format and the output is always re-validated locally. Failure raises `LLMStructuredOutputError` (with `raw_output` and `correlation_id`).

## Providers

- `OpenAIProvider(settings, http_client=None, sleep=asyncio.sleep)`: wraps the official `openai` SDK (pinned). `http_client` and `sleep` are injection points used by tests (httpx `MockTransport`); the SDK's own retries are disabled.
- `MockProvider`: scripted (`enqueue`, `enqueue_stream`, `enqueue_error`), records requests, deterministic, no network.

## Errors

`LLMError` is the base; each carries `correlation_id` and never any credential.

| Error                            | Cause                                 | Retried |
| -------------------------------- | ------------------------------------- | ------- |
| `LLMTimeoutError`                | request timeout                       | yes     |
| `LLMRateLimitError`              | HTTP 429                              | yes     |
| `LLMServerError`                 | HTTP 5xx or connection failure        | yes     |
| `LLMClientError` (`status_code`) | other 4xx                             | no      |
| `LLMInvalidResponseError`        | non-JSON body, no choices, no content | no      |
| `LLMStructuredOutputError`       | output fails the caller's schema      | no      |
| `LLMConfigurationError`          | missing API key                       | n/a     |

Retry policy: `retry.call_with_retry` retries only transient errors, exponential backoff `base * 2**attempt` (defaults 0.5s, 1s), `llm_max_retries` retries (default 2, so 3 attempts). For streaming only opening the stream is retried; mid-stream failures raise, because replaying would duplicate text.

## Configuration (pydantic-settings, `AGENTFLOW_` prefix)

| Variable                                 | Default       |
| ---------------------------------------- | ------------- |
| `AGENTFLOW_OPENAI_API_KEY` (SecretStr)   | unset (fails) |
| `AGENTFLOW_OPENAI_BASE_URL`              | OpenAI        |
| `AGENTFLOW_LLM_MODEL`                    | `gpt-4o-mini` |
| `AGENTFLOW_LLM_TIMEOUT_SECONDS`          | `30`          |
| `AGENTFLOW_LLM_MAX_RETRIES`              | `2`           |
| `AGENTFLOW_LLM_RETRY_BASE_DELAY_SECONDS` | `0.5`         |

`LLMRequest.model` overrides the default per call.

## Security

- The key is a `SecretStr`, read only from settings/env, never hardcoded, never in reprs, error messages or logs (the package does no logging of requests). It is only sent in the `Authorization` header to OpenAI.
- Nothing here is exposed to the frontend; apps/web has no dependency on this package.
- Error messages are generic (status code and correlation id only) because SDK errors may echo request details.

## Correlation IDs and cost

Every request gets a correlation id (caller-supplied or a generated uuid4 hex), sent upstream as `X-Request-ID` and returned on responses, chunks and errors. Cost is estimated from `pricing.OPENAI_PRICES_PER_MILLION`; unknown models yield `None`. These are estimates, not billing records.
