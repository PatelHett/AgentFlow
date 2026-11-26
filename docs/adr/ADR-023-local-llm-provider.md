# ADR-023: Local LLM provider

- **Status:** Implemented (pending approval)
- **Phase:** 7 – Agent Platform
- **Priority:** High
- **Depends on:** ADR-002, ADR-008, ADR-010, ADR-020
- **Gate:** Previous ADR must be READY with all acceptance tests passing before this one starts.

## Decision

Add an optional Ollama compose profile and an `OllamaProvider` behind the existing `LLMProvider` interface (`complete`, `complete_structured`, `stream`). It is usable when no OpenAI key exists. Provider selection is: Agent configuration, then organization default, then environment. Each model has capability flags (tool calling, JSON/schema output), and publishing an Agent whose model lacks a needed capability is rejected. Model download is an explicit, documented user action; nothing downloads automatically. When this provider is used, Message and web content never leaves the machine. Quality is lower than hosted models, and the documentation says so.

## Context

`packages/llm` has `OpenAIProvider` and `MockProvider`; with no `AGENTFLOW_OPENAI_API_KEY` the provider raises `LLMConfigurationError` and agents cannot run. The project policy is Docker only with no live credentials. A local model makes the agent platform usable offline and keeps Mailbox content on the host.

## Alternatives considered

- Only the mock provider without a real local option: rejected; the mock cannot show real behaviour.
- Embedding a model runtime inside the worker image: rejected; large image, hard to update, memory competes with the worker.
- Automatic model download on first use: rejected; multi-gigabyte network and disk surprise, and an implicit outbound call.
- Exposing Ollama's port for convenience: rejected; it has no authentication.

## Consequences

- + Works without any key; private data stays local.
- - Smaller models are weaker at structured output, tool calling and long context; more malformed output and retries.
- - Needs RAM and disk; inference can be slow on CPU.

## Scope (requirements)

### Compose

- An `ollama` service under a compose profile (`profiles: ["local-llm"]`), on the internal network only, no published port, a named volume for models, a memory limit (`mem_limit`, default 8 GiB; Proposed details), a health check on its API.
- Default off: `make up` does not start it; `make up-local-llm` (or `docker compose --profile local-llm up`) does.
- The worker reaches it by service name via `AGENTFLOW_OLLAMA_BASE_URL` (default `http://ollama:11434`).

### Provider

- `OllamaProvider` implements `complete`, `complete_structured` (using Ollama's JSON/schema `format` option, then re-validating locally exactly like the OpenAI provider) and `stream`.
- Estimated cost is always zero (`estimated_cost_usd = 0`), usage tokens come from the response. `Usage` marks the cost as complete.
- Errors use the existing `LLMError` hierarchy plus `LLMModelNotFoundError` (model not pulled), `LLMResourceError` (out of memory), reusing `LLMTimeoutError` for slow inference.
- Malformed-output retry: when structured output fails local validation, retry up to the Agent's max retries (ADR-020), re-sending the schema and the validation error (not the raw model output as an instruction).
- Per-request timeout: 120 s default (local inference is slow); streaming opening retried like ADR-008.

### Selection

1. The Agent Version's configured provider/model (ADR-020), if set.
2. Else the organization's default provider (an organization setting, Owner/Admin).
3. Else the environment default (`AGENTFLOW_LLM_PROVIDER`, today implicitly `openai`; accepted values `openai`, `ollama`, `mock`).

The resolved provider and model are recorded on the Step (ADR-020). A provider not configured in the environment (for example `openai` without a key, `ollama` without the profile running) is rejected at publish.

### Capability flags

A model registry (trusted code or config) lists per model: `tool_calling` (bool), `json_output` (bool), `schema_output` (bool), `context_window`. Publish rejects an Agent when: it has any Tool but the model lacks `tool_calling`; its node needs structured output but the model lacks `json_output`/`schema_output`. Unknown models are treated as having no capabilities until registered.

### Model management

- Pulling a model is a manual command documented in `docs/architecture/llm-provider.md` (for example `docker compose exec ollama ollama pull <model>`); a `make ollama-pull MODEL=...` wrapper is allowed. The application never pulls a model.
- A health endpoint reports whether a configured model is present, so the Agent page can show "model not pulled" before a run.

## Validation rules

Save time (Agent Draft): the provider name is one of the known providers; model name matches `^[A-Za-z0-9._:/-]{1,100}$`; temperature 0-2.

Publish time: provider is configured and reachable, model is listed in the registry and present locally, required capabilities present. Failing any of these refuses the publish with a typed issue (`MODEL_NOT_AVAILABLE`, `MODEL_MISSING_CAPABILITY`, `PROVIDER_NOT_CONFIGURED`).

Run time: the model is rechecked as present; if absent the Step fails with `LLMModelNotFoundError`. Capability flags are not rechecked beyond the publish snapshot (the snapshot is part of the Agent Version).

## Limits

- Request timeout 120 s (Agent timeout still caps the whole run: default 120 s, max 600 s).
- Context window: from the registry per model; prompts larger than 75% of it are truncated by the runtime at the Untrusted Content blocks first (ADR-031) and recorded as `context_truncated`.
- Output tokens per call: 2,048 default (Proposed details).
- Concurrency: 1 inference at a time per Ollama instance by default (queueing); queue wait counts toward the timeout.
- Memory: container limit (default 8 GiB).
- Malformed-output retries: Agent max retries (default 2, max 5).

## Failure cases

| Situation | Typed error | State | What the user sees |
| --- | --- | --- | --- |
| Ollama service not running | `LLMServerError` (connection) | retried per ADR-008, then Step FAILED | "Local model service is not running; start the local-llm profile" |
| Model not pulled | `LLMModelNotFoundError` | Step FAILED, not retried | Model name and the documented pull command |
| Out of memory | `LLMResourceError` | Step FAILED, not retried | "Model needs more memory" |
| Slow inference / timeout | `LLMTimeoutError` | retried then Step FAILED | Elapsed time |
| Malformed or schema-invalid output after retries | `LLMStructuredOutputError` | Step FAILED | Validation message (raw output redacted) |
| Capability missing at publish | `MODEL_MISSING_CAPABILITY` | no version | Which capability |
| Provider not configured | `PROVIDER_NOT_CONFIGURED` | no version / Step FAILED | Which provider |

## Security considerations

- Ollama is on the internal compose network only, unpublished, with no authentication, so network isolation is its only control. It must never be exposed; compose config tests assert there is no `ports:` entry (ADR-018).
- With this provider, Message, web and memory content stays on the machine, because no request leaves the compose network. This is only true if no other provider or Tool sends it out; the ADR-031 egress rule still applies to Tools.
- A local model is not safer against prompt injection; smaller models are often easier to steer. Backend enforcement (Grants, Sensitive Tools, Approvals) is unchanged and independent of the model.
- Model files are downloaded by the user from a source they choose; they are untrusted binaries run inside the container with no host mounts other than the model volume and no secrets in its environment.
- Logs never contain prompts or completions beyond redacted excerpts (ADR-016).

## Related ADRs

ADR-002 (compose), ADR-008 (provider interface, errors, retries), ADR-010 (runtime), ADR-016 (usage, redaction), ADR-017 (token quotas count tokens; local cost is zero), ADR-018 (network exposure), ADR-020 (Agent config, publish checks), ADR-021 (SearXNG, same internal-network pattern), ADR-027 (Evaluator calls use the same provider), ADR-031.

## Acceptance tests

- [ ] `make up` does not start Ollama; the `local-llm` profile does, healthy, with no published port.
- [x] `OllamaProvider` passes the shared provider contract tests (complete, structured, stream) against a recorded-response fake; no model download in CI.
- [x] Provider selection order Agent, organization default, environment.
- [ ] Publish rejects a tool-using Agent on a model without `tool_calling`; accepts one with it.
- [x] Model not pulled gives `LLMModelNotFoundError` with the documented command; no automatic download occurs (network-egress test).
- [x] Timeout, out-of-memory and malformed-output retry paths produce the typed errors above.
- [ ] Estimated cost is zero and tokens are recorded; quotas count tokens.
- [ ] With only this provider configured, a Mailbox-reading Workflow produces no outbound request beyond the compose network (egress test with network disabled).
- [x] Documentation states the quality limitation.

Unticked on purpose: the compose profile is only verified as rendered configuration (nothing was started or pulled, so "healthy" is unproven); publish checks belong to ADR-020 (the resolver raises the typed errors, see integration points); the quota and network-disabled Mailbox egress checks need a live Ollama and were not run.

Owner-extension criteria (all met, each with tests, see Test results):

- [x] OpenAI-compatible provider passes the shared provider contract suite and its own tests (base URL, headers, JSON mode with one retry, streaming, retries, normalised errors, key secrecy).
- [x] Provider settings API: Admin/Owner write, member list without secrets, cross-organization 404, write-only encrypted key, audit entries, test connection, presets, refusal without an encryption key.
- [x] Resolution Agent, organization default, environment in the generator and the worker's agent executor, with capability flags and a typed error.
- [x] UI page with component tests and a Playwright test.
- [x] Migration `0013` (down revision `0010`) keeps the models-vs-migration drift test and the up/down round trip green.

## Proposed details (not yet reviewed)

- Compose profile name `local-llm`, memory limit 8 GiB, concurrency 1, output token default 2,048, request timeout 120 s.
- Error names `LLMModelNotFoundError`, `LLMResourceError`, issue codes `MODEL_NOT_AVAILABLE`, `MODEL_MISSING_CAPABILITY`, `PROVIDER_NOT_CONFIGURED`.
- Registry format for capability flags and the 75% context truncation rule.
- Organization default provider setting (new column on organization settings).

## Notes

- Suggested starting models and expected hardware are documented at implementation time, not here, because they change quickly.
- GPU passthrough is not covered; CPU inference works but is slow.
- Deferred roadmap items (no ADR): MCP, social-media, data-analysis, document, meeting and developer agents.

## Addendum 2026-11-26: owner extension (router / free OpenAI-compatible key, configurable from the UI)

Decided by the owner after this ADR was written. The owner will supply a Groq, OpenRouter or similar OpenAI-compatible key and wants it configurable from the UI. Added to scope:

1. `OpenAICompatibleProvider` in `packages/llm` (configurable base URL, model, extra headers; complete, structured output with local validation and one retry, streaming, timeouts, retries, usage and cost where reported, normalised errors, key never in logs, reprs or errors).
2. Organization-level provider settings: table `llm_provider_configs` (migration `0013`, down revision `0010`), API under `/organizations/{id}/llm-providers` (Admin/Owner write, any member lists without secrets, cross-organization 404, write-only key encrypted with the ADR-013 cipher and key id, audit entries, "test connection", Groq and OpenRouter presets). Saving a key with an empty `AGENTFLOW_ENCRYPTION_KEYS` is refused; `make env` generates one.
3. Provider resolution through `resolve_llm_provider(organization, requested)`: Agent config, then organization default, then environment, with capability flags and a typed `LLMCapabilityError`.
4. UI "Settings: LLM providers" (Admin/Owner): list, add, edit, delete, set default, test connection, write-only key field.

The Ollama provider and compose profile stay in scope as code and configuration only: no Ollama image and no model was pulled for this work (owner decision); Ollama is tested against a fake HTTP server.

## Implementation notes

- **Providers** (`packages/llm`): `openai_compatible.py` (plain httpx; JSON mode by default, `json_schema` mode optional; `structured_with_retry` in `structured.py` re-asks once with the schema and the validation message, never the raw output, and sums usage over attempts), `ollama_provider.py` (`/api/chat` only; `LLMModelNotFoundError` carries the manual pull command; out-of-memory messages map to `LLMResourceError`; cost always 0), `capabilities.py` (prefix registry; unknown model means no capabilities), `resolution.py` (`LLMProviderResolver` protocol, `LayeredProviderResolver`, `ProviderSpec`, `build_provider`). New env settings: `AGENTFLOW_LLM_PROVIDER` (`openai` default, `ollama`, `mock`), `AGENTFLOW_OLLAMA_BASE_URL`, `AGENTFLOW_OLLAMA_MODEL`, `AGENTFLOW_OLLAMA_TIMEOUT_SECONDS`.
- **Settings API** (`apps/api`): model `LLMProviderConfig`, repository, `LLMProviderService`, router `app/api/llm_providers.py`, permissions `llm_providers:read` (every role) and `llm_providers:manage` (Admin, Owner). The schemas deliberately have no model-level validators, because FastAPI echoes the whole input of a failed model validator in its 422 body and that would include the key; cross-field rules live in the service.
- **Consumers**: the generator's `get_llm_provider` dependency resolves per organization (organization default, then environment; a disabled provider is ignored). The worker's `agent.llm` handler resolves through `make_agent_handler(..., resolver=...)` using `worker/llm_wiring.py` (the worker repeats the small decrypting query because it may not import the API) and records `llm_provider` and `llm_model` in the step details. Tools that call a model still use the environment default (a tool factory has no organization).
- **Compose**: service `ollama` under profile `local-llm` (pinned image tag `0.6.5`, internal network, no `ports`, volume `ollama_models`, `mem_limit` 8 GiB, health check `ollama list`); `make up-local-llm`, `make ollama-pull MODEL=...`. `make env` now also generates `AGENTFLOW_ENCRYPTION_KEYS`.
- **UI**: `apps/web/features/llm-providers` and `app/settings/llm-providers`; the existing BFF proxy already allows `/organizations/...`, so no BFF change was needed.

### Integration points for the parallel ADRs

- **ADR-020 (Agent configuration and versioning):** the Agent Version's model fields map to `RequestedProvider(provider, model)`. Publish should call `resolver.resolve_llm_provider(organization_id, requested, needs=[Capability.TOOL_CALLING, ...])` and map `LLMCapabilityError` to `MODEL_MISSING_CAPABILITY` and `LLMConfigurationError` to `PROVIDER_NOT_CONFIGURED`; `ResolvedProvider.provider_name` and `.model` are what to snapshot on the Agent Version and Step. Today the worker reads `provider` and `model` from the `agent.llm` node config; ADR-020's `agent.run` handler should pass the same `RequestedProvider`. Presence of a local model ("not pulled") is only detected at run time (`LLMModelNotFoundError`); there is no publish-time reachability probe yet.
- **ADR-019 / ADR-009 (node catalog, generator):** `GenerationService` still receives an `LLMProvider | None` from the dependency `get_llm_provider`; it is now organization-aware. The generator does not enforce capabilities (permission is checked first so configuration is not revealed to viewers); if ADR-019 wants that, call the resolver with `needs=[Capability.JSON_OUTPUT]` after `require(...)`.
- **ADR-027 (Evaluator):** use the same resolver.

## Test results

Actual results on the integration branch plus this work (shared dev Postgres on :5433, no network, no real key):

- `uv run pytest` (whole repo, including DB, worker, Temporal and infrastructure tests): 1438 passed, 1 xfailed, 1 failed, 4 errors. The 4 errors were Postgres `too many clients already` (other agents share the server) and passed on rerun; the failure is `apps/worker/tests/scheduling/test_scheduled_trace_and_quota.py`, a timing test ("timed out waiting for two completed fires") that fails intermittently under load (machine load average about 22); a different test of that file failed on each rerun, 11 to 15 of 17 passing. It does not use the code changed here, but it was not proven green on this branch.
- `uv run pytest apps/api -q` with a copied `.env` and no exported variables: 577 passed; 1 failed and 3 errors from the same connection limit, which pass when rerun (4 passed).
- `packages/llm`: 106 tests (shared contract suite now runs against mock, OpenAI, OpenAI-compatible and Ollama).
- `ruff check` and `ruff format --check`: clean. `mypy` (both runs of `make typecheck`) clean. `lint-imports`: 11 contracts kept. `pnpm lint`, `pnpm typecheck`, `pnpm test` (178), `pnpm check:cycles`, `pnpm --filter @agentflow/web build`: pass. Playwright (own API :8100, Next :3100, fake provider :8101): 6 passed (one earlier run failed on a cold Next compile of the existing editor test and passed on rerun).
- Migration `0013`: the models-vs-migration drift test and the up/down round trip pass.

## Known limitations

- **Wave 1 integration.** The Agent publish path, the Playground and the `agent.run` executor now use `LLMProviderResolver` directly (`RequestedProvider(provider, model)`); `LLMCapabilityError` becomes `MODEL_MISSING_CAPABILITY` and `LLMConfigurationError` becomes `PROVIDER_NOT_CONFIGURED` at publish. The API dependency is `get_llm_resolver` (organization providers from the database); `get_llm_provider` is built on it. `agentflow_llm.FactoryProviderResolver` (one provider factory, one provider name) serves tests and a worker started without a database layer. There is still no publish-time reachability or "model pulled" probe.

- No real provider call was made anywhere: Groq, OpenRouter and OpenAI were never contacted (no live credentials, by policy). All provider behaviour is verified against fake HTTP transports and a fake server, so real-service quirks (for example a router rejecting `response_format` or `stream_options`) are untested. If a router rejects JSON mode, the provider surfaces a normalised client error.
- Ollama: no image and no model was pulled, so the compose service was only validated as rendered configuration (it was never started or health-checked), the pinned image tag `0.6.5` was not verified against the registry, and the Ollama wire handling follows the documented API and is tested against a fake only. Acceptance items needing a live Ollama (healthy profile, Mailbox workflow with the network disabled) are not met.
- Publish-time checks (`MODEL_NOT_AVAILABLE`, `MODEL_MISSING_CAPABILITY`, `PROVIDER_NOT_CONFIGURED`) are not wired into any publish endpoint because Agent publishing is ADR-020; the resolver raises the typed errors and ADR-020 must map them.
- Context-window truncation (75% rule, `context_truncated`), the model-present health endpoint and the one-inference-at-a-time queue are not implemented; the registry carries `context_window` only.
- Quota counting of Ollama tokens relies on the existing step usage metering; it was not re-tested end to end for this provider.
- The capability registry is a code list of model-name prefixes; an unknown router model has no capabilities (agents on it fail only if a capability is required). There is no UI to register capabilities.
- Only the key's presence is shown in the UI (`key saved`); the last four characters are not stored or shown.
- `make db-reencrypt` does not re-encrypt provider keys (see `docs/architecture/secrets.md`).
- Base URLs are admin-supplied and the API makes the "test connection" request server-side; there is no private-address filter (Ollama legitimately lives on the internal network). Only Admins and Owners can set them.
- The mock provider is refused in production but nothing else restricts the environment `AGENTFLOW_LLM_PROVIDER=mock`.
- Tools that call a model (`email.summarize`) do not use organization providers yet.

## Completion record

- Commit hash: _pending_
- Result: _READY / BLOCKED_
