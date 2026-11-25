# ADR-008: LLM provider abstraction

- **Status:** Implemented (pending approval)
- **Phase:** 3 – AI Intelligence
- **Priority:** Critical
- **Depends on:** ADR-001
- **Gate:** Previous ADR must be READY with all acceptance tests passing before this one starts.

## Decision

Define a provider-independent LLM interface with an OpenAI implementation, structured output, streaming, retries, cost tracking, and a mock provider.

## Context

Avoid vendor lock-in and make AI behavior testable deterministically in CI.

## Alternatives considered

- Call OpenAI SDK directly: rejected, couples business logic.
- Third-party gateway: deferred.

## Consequences

- + Swappable providers; deterministic tests.
- - Lowest-common-denominator risk in interface.

## Scope (requirements)

- Common provider interface; OpenAI provider.
- Structured JSON output; streaming.
- Configurable model selection; timeouts; retry on transient errors.
- Token and cost tracking; request correlation IDs.
- Mock provider for tests.

## Acceptance tests

- [x] Provider contract tests.
- [x] Structured output validation.
- [x] Streaming.
- [x] Timeout and rate-limit handling.
- [x] Invalid response handling.
- [x] Mock provider.
- [x] Token usage accounting.

## Security considerations

- API keys never exposed to the frontend; never logged.

## Implementation notes

- Shared uv workspace package `packages/llm` (`agentflow_llm`) so `apps/api` and `apps/worker` can both use it without importing each other; an import-linter contract keeps it independent of both. Not yet a dependency of either app (first consumers are ADR-009/010). See `docs/architecture/llm-provider.md`.
- Async `LLMProvider` protocol: `complete`, `complete_structured(request, schema)`, `stream`. Structured output uses a caller-supplied pydantic model (OpenAI `json_schema` response format plus local validation; `LLMStructuredOutputError` on failure).
- `OpenAIProvider` wraps `openai==2.9.0` with the SDK's own retries disabled; own retry policy retries 429/5xx/timeouts/connection errors with exponential backoff (0.5s, 1s, default 2 retries) and never 4xx. Timeouts via settings. Typed error hierarchy; generic error messages.
- Token usage and estimated USD cost per request from a static price table (unknown model gives `None`). Correlation id (supplied or generated) is sent as `X-Request-ID` and returned on responses, stream chunks and errors.
- `MockProvider` scripts replies, streams and errors and records requests.
- Settings: `AGENTFLOW_OPENAI_API_KEY` (SecretStr), `AGENTFLOW_LLM_MODEL`, `_LLM_TIMEOUT_SECONDS`, `_LLM_MAX_RETRIES`, `_LLM_RETRY_BASE_DELAY_SECONDS`, `_OPENAI_BASE_URL`. Missing key raises `LLMConfigurationError`.
- Tests use TDD at four seams: one provider contract suite run against mock and OpenAI, failure handling, structured output, usage/cost/correlation. The OpenAI HTTP layer is faked with `httpx.MockTransport`; no network, key or real API call. Async tests use anyio's bundled pytest plugin (no new dependency).
- Shared files touched: root `pyproject.toml` (workspace member and source, ruff first-party, mypy path, pytest testpaths/pythonpath, import-linter root package and one contract), `Makefile` (mypy paths), `.env.example` (LLM variables), `docs/adr/README.md` (status row), `uv.lock`.

## Test results

Run on the implementation branch:

- `uv run pytest`: 58 passed (48 in `packages/llm/tests`, 10 pre-existing).
- `uv run ruff check .`: all checks passed; `ruff format --check .`: 45 files already formatted.
- `uv run mypy` (Makefile paths, strict): no issues found in 45 source files.
- `uv run lint-imports`: 4 contracts kept, 0 broken.
- `pnpm lint`, `pnpm typecheck`, `pnpm test` (2 passed), `pnpm check:cycles`: pass.
- Not run: real OpenAI calls (by design); `pnpm build` and Docker tests are unaffected by this ADR.

## Known limitations

- Streaming retries only cover opening the stream; a failure mid-stream raises without retry.
- No jitter and no `Retry-After` handling in backoff; no overall deadline across retries.
- Cost uses a static, hand-maintained price table (gpt-4o, gpt-4o-mini); estimates only, not billing.
- Structured output uses non-strict `json_schema` mode, so local validation is the guarantee.
- Only the OpenAI chat-completions API and text messages; no tool calling or images (agent runtime may extend the interface in ADR-010).
- Not yet wired into `apps/api` or `apps/worker` and no factory/DI; the apps construct `OpenAIProvider(OpenAISettings())`.
- No logging or metrics hooks yet (ADR-016); the package logs nothing, so the key cannot leak through it.
- The real OpenAI wire behaviour is verified only against faked HTTP responses shaped like the documented API.

## Completion record

- Commit hash: the commit carrying this record on `feature/adr-008-llm-abstraction` (see `git log`)
- Result: READY (pending approval)
