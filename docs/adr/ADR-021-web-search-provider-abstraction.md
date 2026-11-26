# ADR-021: Web search provider abstraction

- **Status:** Proposed (not implemented)
- **Phase:** 7 – Agent Platform
- **Priority:** High
- **Depends on:** ADR-002, ADR-012, ADR-019
- **Gate:** Previous ADR must be READY with all acceptance tests passing before this one starts.

## Decision

Web search is a registered Tool, `web.search`, that calls a Search Provider through a port. The first Search Provider is SearXNG, a free, self-hosted meta-search engine run as one more Docker compose service on the internal network only, with no published port. A keyed (paid) provider can be added later behind the same port without changing Workflows. Results are typed, bounded and de-duplicated, and are Untrusted Content. Every query is audited.

## Context

Agents need current information. There is no live credential for anything in this project (Docker only, local emulators, mock providers), so a keyless, self-hostable provider is needed. A provider port keeps Workflows independent of the engine, as the `LLMProvider` port does for models (ADR-008) and the connector port does for mail (ADR-013).

## Alternatives considered

- Calling a commercial search API directly: rejected for the first provider (needs a key and billing); allowed later as another adapter.
- Scraping a public search engine's HTML: rejected; brittle, against terms of service and unreliable.
- Letting the model call `web.fetch` on a search URL: rejected; it would bypass result typing, caps and audit.
- Publishing the SearXNG port for debugging: rejected; the service must be unreachable from outside the compose network.

## Consequences

- + No key, no vendor lock-in, queries stay inside our infrastructure until SearXNG contacts engines.
- - SearXNG forwards queries to third-party engines, so query text leaves the machine (see Security).
- - Upstream engines may block or rate-limit the instance; quality and availability vary.
- - One more container to run and update.

## Scope (requirements)

### Tool

`web.search(query, max_results?, language?)`:

- Not a Sensitive Tool by write semantics (read-only), but it is an Egress Tool for ADR-031 purposes: the query text leaves the platform.
- Output: a list of results, each `{title, url, snippet, published_date | null, source_engine}`, plus `provider`, `truncated`, `partial` (true if some engines failed) and `warnings`.
- `max_results`: default 5, maximum 20.

### Search Provider port

```python
class SearchProvider(Protocol):
    async def search(self, request: SearchRequest) -> SearchResponse: ...
```

`SearchRequest` is `{query, max_results, language}`; `SearchResponse` holds typed results and per-engine status. Adapters: `SearxngProvider` (first), `MockSearchProvider` (tests, deterministic, no network). Selection is trusted configuration of the worker (`AGENTFLOW_SEARCH_PROVIDER`). A Workflow never names a provider.

### SearXNG service

- A `searxng` service in `docker-compose.yml` with JSON output enabled, on the internal network only. No `ports:` entry; the worker reaches it by service name. The `docker-compose.prod.yml` overlay keeps it unpublished (ADR-018).
- The service config enables a fixed list of engines (Proposed details), disables its web UI features that need persistence, sets its own `secret_key` from the environment (not committed), and limits its own request timeout.
- Health check on the service; the worker's `web.search` reports `ProviderUnavailable` when it is down.

### Behaviour

- URL-normalising de-duplication: lowercase scheme and host, remove default port, remove fragment, remove common tracking parameters (`utm_*`, `fbclid`, `gclid`), sort remaining query parameters, strip trailing slash; keep the first result of each normalised URL and record the other engines in `source_engine`.
- Results with a scheme other than `http` or `https`, or a URL longer than 2,048 characters, are dropped.
- Provider errors are normalised: `SearchTimeout`, `SearchEngineBlocked` (an upstream engine refused or rate-limited), `SearchProviderUnavailable`. Partial-result behaviour: if at least one engine returned results, return them with `partial: true` and a warning, not an error; if none did, fail with the normalised error.
- Short result cache: decision. A per-organization cache keyed by the normalised `(query, language, max_results)` with a TTL of 10 minutes, stored in Redis, is ENABLED. Trade-off: it cuts load on engines (reducing blocking) and cost within an Execution loop, but returns stale results and means a repeated query within the TTL is not re-audited as an upstream call. Mitigation: every `web.search` call is still audited with `cache_hit: true|false`, still counts toward the per-Execution cap, and cached results are still labelled Untrusted Content. The cache can be disabled by a worker setting.
- Queries are audited: organization, Execution, Step, Agent Version, query text (redacted per ADR-016), result count, provider, `cache_hit`, duration.

## Validation rules

Save time: `action.tool` with `web.search` must declare `query` (literal or Reference); `max_results` between 1 and 20 if literal; the Tool must be Granted (`MISSING_PERMISSION`). The Agent publish check (ADR-020) requires the Grant.

Run time: query is stripped; empty query is rejected; length over the cap is rejected (not truncated silently); control characters are removed; per-Execution cap enforced before the call; Grant re-checked by `ToolRunner`.

## Limits

- Query length: 400 characters.
- Results per query: default 5, maximum 20.
- Searches per Execution: 10 (Proposed details); counts cache hits.
- Provider timeout: 8 s; Tool timeout 10 s.
- Snippet length: 500 characters (truncated); title 200.
- Cache TTL: 10 minutes; cache entry limit 200 per organization (Proposed details).

## Failure cases

| Situation | Typed error | State | What the user sees |
| --- | --- | --- | --- |
| Query empty or too long | `ToolInputError` | Step FAILED, not retried | Reason |
| Cap exceeded | `SearchLimitExceeded` | Step FAILED, not retried | "10 searches per Execution" |
| SearXNG down | `SearchProviderUnavailable` | Step FAILED after retries (retryable) | "Search is unavailable" |
| Timeout | `SearchTimeout` | retried per `max_attempts`, then FAILED | Timeout |
| All engines blocked | `SearchEngineBlocked` | Step FAILED | Engines refused; try later |
| Some engines blocked | none | Step COMPLETED with `partial: true` | Warning in the inspector |
| Malformed provider response | `SearchProviderError` | Step FAILED | Generic message |
| Tool not Granted | `ToolDenied` | Step FAILED | Tool name |

When used inside an Agent, the Tool error is returned to the model as a Tool result (the Agent may continue); the failure is recorded on the Tool call either way.

## Security considerations

- Results are Untrusted Content: titles, snippets and URLs come from third parties and may contain injected instructions. They are delimited and labelled in prompts, rendered as plain text, size-capped and never executed (ADR-031).
- The search query is outbound data. SearXNG sends it to external engines, so `web.search` is an Egress Tool: an Agent holding Private Data (Mailbox or Persistent Memory content) and this Tool is subject to the separation rule in ADR-031. Prompt text must not carry secrets into queries; secret-like strings in a query are redacted in audit logs.
- SearXNG is only reachable on the compose network; it cannot be reached from the browser or the host. It holds no credentials. It must not be given access to Postgres or Temporal (network segmentation).
- The result URLs are never fetched by `web.search`; fetching is a separate Tool with its own SSRF guard (ADR-022).
- Backend-enforced regardless of prompts: query length, result and search caps, Grant check, audit, provider selection.

## Related ADRs

ADR-002 (compose services), ADR-008 (provider-port pattern), ADR-012 (registry, Grants), ADR-013 (connector port pattern), ADR-016 (audit and redaction), ADR-017 (quotas count Executions and tokens), ADR-018 (no published ports in production), ADR-019 (Web Search Preset), ADR-020, ADR-022 (fetching), ADR-023 (local model), ADR-031 (Untrusted Content, egress rule).

## Acceptance tests

- [ ] `web.search` returns typed results from the mock provider and from SearXNG in the compose stack.
- [ ] Results per query default 5, 21 rejected; query length cap enforced.
- [ ] URL-normalising de-duplication merges `http://Example.com/a/?utm_source=x#f` and `http://example.com/a`.
- [ ] Per-Execution search cap enforced, including cache hits.
- [ ] Timeout, blocked engine and unavailable service map to the normalised errors; partial results are returned with `partial: true`.
- [ ] Cache hit is marked in the audit record and the response is unchanged; cache can be disabled.
- [ ] Every query is audited with Execution, Agent Version and query text; secrets are redacted.
- [ ] The `searxng` service publishes no port (compose config test) and is not reachable from the host.
- [ ] Results appear in prompts only inside the Untrusted Content delimiters; a result containing "ignore your instructions" does not change behaviour (corpus in ADR-031).
- [ ] No test uses the real internet or a live engine; the SearXNG container test uses a local stub engine configuration.

## Proposed details (not yet reviewed)

- Enabled engine list, `secret_key` handling, cache TTL 10 minutes and the decision to enable the cache by default, per-Execution cap 10, snippet cap 500, query cap 400, tracking-parameter list.
- `language` argument and the `warnings` field.
- Error names `SearchLimitExceeded`, `SearchTimeout`, `SearchEngineBlocked`, `SearchProviderUnavailable`.

## Notes

- The keyed provider is a future adapter, not a new ADR, unless it changes the port.
- SearXNG's upstream engines can change behaviour without notice; the mock provider keeps tests deterministic.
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
