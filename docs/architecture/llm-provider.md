# LLM provider abstraction (ADR-008)

Shared uv workspace package `packages/llm` (import name `agentflow_llm`). Both `apps/api` (ADR-009 generator) and `apps/worker` (ADR-010 agent runtime) depend on it; neither imports the other. An import-linter contract forbids `agentflow_llm` from importing `app` or `worker`. The API (generator) and the worker (agent steps) use it through the resolver described below.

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

## Providers added by ADR-023

- `OpenAICompatibleProvider(OpenAICompatibleConfig, http_client=None, sleep=...)`: any OpenAI-compatible chat-completions service (Groq, OpenRouter, vLLM). Plain httpx, so the base URL, model, extra headers, timeout and retries are all configuration. `complete`, `stream` (SSE, open retried, final chunk carries usage), `complete_structured` in JSON mode (default; the schema is sent as an instruction) or `json_schema` mode. Output is always validated locally and a failure is re-asked once with the schema and the validation message (never the raw output). Usage from the response is summed over both attempts. Cost is estimated from the price table; models ending in `:free` (OpenRouter) cost zero; unknown models have `estimated_cost_usd = None`.
- `OllamaProvider(OllamaConfig)`: `/api/chat` only (it never calls `/api/pull`). Cost is always zero, tokens come from `prompt_eval_count` / `eval_count`, default output cap 2,048 tokens, default timeout 120 s. Structured output uses Ollama's `format` option with the schema, re-validated locally, retried up to `malformed_retries` (default 2).
- New errors: `LLMModelNotFoundError` (model not pulled; message carries the manual command `docker compose exec ollama ollama pull <model>`; not retried), `LLMResourceError` (out of memory; not retried), `LLMCapabilityError` (model lacks a needed capability; has `.missing`). Service not running is `LLMServerError` ("start the local-llm profile") and is retried like any 5xx.
- The key of every provider is a `SecretStr`; reprs, `model_dump`, errors and logs never contain it.

## Provider resolution

`LLMProviderResolver.resolve_llm_provider(organization_id, requested=None, *, needs=())` returns a `ResolvedProvider` (provider, type, name, resolved model, capabilities, `source`). Order:

1. the Agent's `RequestedProvider(provider, model)` (a provider name or type; a model alone keeps the default provider but overrides its model),
2. the organization default (an enabled `llm_provider_configs` row with `is_default`),
3. the environment (`AGENTFLOW_LLM_PROVIDER`: `openai` (default), `ollama`, `mock`).

A provider that is not configured raises `LLMConfigurationError` (subclass of the existing configuration error, so callers that already map it to 503 keep working). `needs` is a list of `Capability` values (`tool_calling`, `json_output`, `schema_output`); a model without one raises `LLMCapabilityError`. Capabilities come from a registry of model-name prefixes (`capabilities.py`); unknown models have none until registered. `LayeredProviderResolver` takes an `OrganizationProviderSource` (the API and the worker each implement it, decrypting keys in memory) so the package has no database code.

Where it is used: the API's `get_llm_provider` dependency (workflow generator) and the worker's `agent.llm` handler (`make_agent_handler(..., resolver=...)`, which records `llm_provider` and `llm_model` in the step details). Tools that call a model (`email.summarize`) still use the environment default because a tool factory has no organization.

## Organization LLM provider settings

Table `llm_provider_configs` (migration `0013`, tenant-scoped per ADR-003): name (unique per organization), type (`openai_compatible | openai | ollama | mock`), base URL, default model, `encrypted_api_key` + `encryption_key_id` (the ADR-013 Fernet cipher), `is_default` (at most one per organization, partial unique index), `enabled`, created/updated by.

API under `/organizations/{id}/llm-providers`:

| Method and path                          | Who           | Notes                                                                                           |
| ---------------------------------------- | ------------- | ----------------------------------------------------------------------------------------------- |
| `GET ""`, `GET /{id}`, `GET /presets`    | any member    | no secrets; `has_key` only; presets for Groq, OpenRouter, OpenAI, Ollama                        |
| `POST ""`, `PATCH /{id}`, `DELETE /{id}` | Admin / Owner | audited (`llm_provider.create/update/delete`, never with the key)                               |
| `POST /{id}/test`                        | Admin / Owner | one tiny completion; returns `{ok, model, latency_ms, error}`; the error never contains the key |

The key is write-only: accepted on create and update, never returned or logged. Saving a key while `AGENTFLOW_ENCRYPTION_KEYS` is empty is refused with 503 and a message naming the variable; `make env` generates one into `.env`. Other organizations' rows are 404. Validation: http(s) base URL without credentials, model name `^[A-Za-z0-9._:/-]{1,100}$`, `openai_compatible` needs base URL and model, `mock` is refused in production, disabling the default clears the default.

## Ollama (local, optional, off by default)

`docker compose --profile local-llm up` (or `make up-local-llm`) starts an `ollama` service: internal network only, no `ports`, a named volume `ollama_models`, `mem_limit` 8 GiB (`AGENTFLOW_OLLAMA_MEM_LIMIT`), health check `ollama list`. `make up` does not start it. Nothing downloads a model automatically: pull one yourself, for example `make ollama-pull MODEL=llama3.1:8b` or `docker compose exec ollama ollama pull llama3.1:8b`. Hardware: CPU inference works but is slow; start with an 8B model and 8 GiB of RAM free.

**Quality limitation:** small local models are markedly weaker than hosted ones at structured output, tool calling and long context; expect more malformed output, retries and slower runs. Backend enforcement (Grants, Sensitive Tools, Approvals) is unchanged and does not depend on the model; a local model is not safer against prompt injection.

## How to add a Groq or OpenRouter key (owner)

1. Run `make env` once (it creates `AGENTFLOW_ENCRYPTION_KEYS` in `.env` if missing) and restart the stack so the API picks it up.
2. Create a free key in the Groq console or at OpenRouter. Do not paste it into chat, a commit or an issue.
3. Sign in as an Admin or Owner, open Workflows, then "Settings: LLM providers".
4. "Add provider", choose the Groq or OpenRouter preset (it fills the base URL and a suggested model; edit the model name freely, for example an OpenRouter model ending in `:free`), paste the key, tick "Use as the organization default", Save.
5. "Test connection". "Connection OK" means one tiny request succeeded. The key is shown nowhere afterwards; to change it open Edit and type a new one.
