# ADR-023: Local LLM provider

- **Status:** Proposed (not implemented)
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
- [ ] `OllamaProvider` passes the shared provider contract tests (complete, structured, stream) against a recorded-response fake; no model download in CI.
- [ ] Provider selection order Agent, organization default, environment.
- [ ] Publish rejects a tool-using Agent on a model without `tool_calling`; accepts one with it.
- [ ] Model not pulled gives `LLMModelNotFoundError` with the documented command; no automatic download occurs (network-egress test).
- [ ] Timeout, out-of-memory and malformed-output retry paths produce the typed errors above.
- [ ] Estimated cost is zero and tokens are recorded; quotas count tokens.
- [ ] With only this provider configured, a Mailbox-reading Workflow produces no outbound request beyond the compose network (egress test with network disabled).
- [ ] Documentation states the quality limitation.

## Proposed details (not yet reviewed)

- Compose profile name `local-llm`, memory limit 8 GiB, concurrency 1, output token default 2,048, request timeout 120 s.
- Error names `LLMModelNotFoundError`, `LLMResourceError`, issue codes `MODEL_NOT_AVAILABLE`, `MODEL_MISSING_CAPABILITY`, `PROVIDER_NOT_CONFIGURED`.
- Registry format for capability flags and the 75% context truncation rule.
- Organization default provider setting (new column on organization settings).

## Notes

- Suggested starting models and expected hardware are documented at implementation time, not here, because they change quickly.
- GPU passthrough is not covered; CPU inference works but is slow.
- Deferred roadmap items (no ADR): MCP, social-media, data-analysis, document, meeting and developer agents.

## Implementation notes

_To be completed after implementation._

## Test results

_To be completed after implementation (actual command output summary, not assumptions)._

## Known limitations

_To be completed after implementation._

## Completion record

- Commit hash: _pending_
- Result: _READY / BLOCKED_
