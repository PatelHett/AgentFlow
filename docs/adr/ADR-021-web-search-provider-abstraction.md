# ADR-021: Web search provider abstraction

- **Status:** Implemented (pending approval)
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

- [x] `web.search` returns typed results from the mock provider and from SearXNG in the compose stack. _Mock: automated test. SearXNG: automated against a fake transport plus one manual live smoke query against the real container (see Test results)._
- [x] Results per query default 5, 21 rejected; query length cap enforced.
- [x] URL-normalising de-duplication merges `http://Example.com/a/?utm_source=x#f` and `http://example.com/a`.
- [x] Per-Execution search cap enforced, including cache hits.
- [x] Timeout, blocked engine and unavailable service map to the normalised errors; partial results are returned with `partial: true`.
- [x] Cache hit is marked in the audit record and the response is unchanged; cache can be disabled.
- [x] Every query is audited with Execution, Agent Version and query text; secrets are redacted. _The Agent Version field exists and is audited when set; nothing sets it until ADR-020 provides Agent Versions._
- [x] The `searxng` service publishes no port (compose config test) and is not reachable from the host. _Config test in `infrastructure/tests/test_search_compose.py`; "not reachable" follows from no `ports:` entry and was not probed from the host with the real compose files._
- [ ] Results appear in prompts only inside the Untrusted Content delimiters; a result containing "ignore your instructions" does not change behaviour (corpus in ADR-031). _Not met: the delimiting is ADR-031's work in the agent runtime. Met here: every result is capped, stripped of control characters and the output is labelled `content_trust: "untrusted"`; see Known limitations._
- [ ] No test uses the real internet or a live engine; the SearXNG container test uses a local stub engine configuration. _Half met: no test uses the real internet (the SearXNG adapter is tested against a fake HTTP transport and the compose contract tests render configuration only), but there is no container test with a stub engine configuration (see Known limitations)._

## Proposed details (approved by the owner)

- Enabled engine list, `secret_key` handling, cache TTL 10 minutes and the decision to enable the cache by default, per-Execution cap 10, snippet cap 500, query cap 400, tracking-parameter list.
- `language` argument and the `warnings` field.
- Error names `SearchLimitExceeded`, `SearchTimeout`, `SearchEngineBlocked`, `SearchProviderUnavailable`.

## Notes

- The keyed provider is a future adapter, not a new ADR, unless it changes the port.
- SearXNG's upstream engines can change behaviour without notice; the mock provider keeps tests deterministic.
- Deferred roadmap items (no ADR): MCP, social-media, data-analysis, document, meeting and developer agents.

## Implementation notes

- **Code**: `packages/tools/src/agentflow_tools/web_search/` (`model` port and types, `errors`, `normalize`, `guard` cache and budget ports with in-memory adapters, `mock`, `searxng`, `tool`). The tool is registered in `default_tool_registry` always (the API needs its descriptor so Grants can enable it); with no provider configured it raises `SearchProviderUnavailable`. Worker wiring: `worker.tool_wiring.build_web_search_dependencies`; Redis adapters: `worker.search_redis` (new dependency `redis==8.2.0` in the worker only).
- **Proposed details adopted as written** (owner approved): engine list, cache (10 minutes, 200 entries per organization, enabled by default), cap 10, snippet 500, query 400, tracking parameters, `language`, `warnings`, error names. Engines: duckduckgo, brave, mojeek. Wikipedia was left out because the engine refuses to load without a configured contact URL. `secret_key` comes from `SEARXNG_SECRET` (generated into `.env` by `make search-up`; the settings file holds only SearXNG's refuse-to-start placeholder).
- **Judgement calls**: `source_engine` is a list (the first engine plus the engines of merged duplicates). Engine failures are modelled on the port as `EngineStatus.error` in `timeout | blocked | error`, so partial-versus-fail is decided once in the tool for every adapter. A partial response is not cached. A query is cleaned (strip, line breaks to spaces, control characters removed) before the 400-character check. Retried Steps count against the per-Execution cap. A call without an Execution id is not capped.
- **Audit**: `ToolContext.audit_details`, `ToolRun.audit_details`, `AuditEntry.details` and `agent_version_id` (also on `ToolIdentity`) are new, generic hooks; the gateway forwards the details of an `invoke` to its later `audit`. The Postgres sink writes them to `details.tool_details` and `details.agent_version_id`. Setting `agent_version_id` is for ADR-020.
- **Compose**: `searxng` is in the opt-in `search` profile, on the new `search` network shared only with the worker, no `ports:`, pinned image (digest in prod), `make search-up` / `make search-down`. The worker joins `search` and gets `AGENTFLOW_REDIS_URL`. Details in `docs/architecture/infrastructure.md` and `docs/architecture/tools.md`.
- **Enabling**: an organization Admin or Owner enables `web.search` through the existing Grants API (`PUT /organizations/{org}/tools/web.search`); no migration is needed.

## Test results

Run on 2026-11-26 in an isolated worktree against the shared dev Postgres (5433), dev Temporal (7233) and dev Redis (6380).

- New tests: `packages/tools/tests/test_web_search.py` (28: the acceptance list through `ToolRunner`), `test_searxng_provider.py` (12, fake HTTP transport), `apps/worker/tests/test_search_redis.py` (4, including one against the real dev Redis with unique keys that are removed afterwards), worker config and wiring tests (2), `infrastructure/tests/test_search_compose.py` (12 over the dev and prod rendering). Each was written red first (import error or failing assertion), except the compose contract tests, which were written after the compose change, and the untrusted-label test, which passed on first run because the behaviour already existed.
- `ruff check`, `ruff format --check`: clean. `mypy` (both runs of `make typecheck`): no issues in 265 and 84 files. `lint-imports`: 11 contracts kept. `pnpm lint`, `typecheck`, `check:cycles`: clean; `pnpm test`: 17 + 169 tests passed.
- Full `uv run pytest` (with Postgres and Temporal): 1387 passed, 1 xfailed, 5 failed, 13 errors on the first full run, all in billing-concurrency and scheduling tests that open many database connections at once while seven other agents shared the same Postgres. The affected files (`test_billing_concurrency.py`, `test_missed_runs.py`, `test_scheduled_trace_and_quota.py`) pass when run alone (9 and 13 passed). Plain `uv run pytest apps/api -q` with a copied `.env`: 558 passed.
- `uv run pytest infrastructure/tests` (compose contract tests plus the real dev and prod stacks): 178 passed, 1 failed: `test_prod_stack.py::test_the_migration_job_ran_before_the_application_started` asserts Alembic head `0008` but the branch is at `0010`; it fails the same way without this change.
- **Live smoke (manual, not in the suite)**: `searxng/searxng:2026.11.17-b99cf7496` started in a separate compose project (`af021-smoke`) with a temporary localhost-only port override, healthy in about 10 s. `curl` for "python programming" returned 36 results with no unresponsive engines. Through the real `SearxngProvider` and `ToolRunner`, `web.search` for "python programming language" returned 5 typed results (python.org, programiz.com, wikipedia.org and others, all from duckduckgo), `partial: false`; a repeat call was a cache hit and the audit details were `{provider: searxng, result_count: 5, cache_hit: false}` then `cache_hit: true`. A container on the same compose network reached `http://searxng:8080/healthz` by service name. The stack, network and volumes were removed afterwards. brave returned results whose URLs have an empty host (`http:///go/v1/...`); the URL filter drops them.

## Known limitations

- **Wave 1 integration.** `ToolIdentity.agent_version_id` is now set by ADR-020's `agent.run` executor, so the audit record of a search made by an Agent names the Agent Version. `web.search` declares `egress=True` and its output reaches an Agent in an `<untrusted source="web">` block (ADR-031).

- **Untrusted Content delimiting is not done.** The agent runtime still adds Tool results to the prompt as plain text (ADR-031 owns the delimiters, the neutralising of delimiter text and the injection corpus). `web.search` only labels its output `content_trust: "untrusted"`, caps lengths and strips control characters. `web.search` is also not yet marked as an Egress Tool in the registry (ADR-031 proposes the label).
- No automated container test with a stub engine; SearXNG is covered by the fake-transport adapter tests and one manual live smoke query. The smoke shows the adapter works today; upstream engines may block or change without notice.
- The Agent Version is audited only when `ToolIdentity.agent_version_id` is set; ADR-020 must set it. Editor presets are ADR-019's.
- The per-Execution counter also counts Temporal retries of a Step, and a call without an Execution id is not capped. Without `AGENTFLOW_REDIS_URL` the cache and counter are per process.
- Redis has no password and holds search queries' normalised hashes and cached results (Untrusted Content) for 10 minutes; it is not published in production.
- In production `SEARXNG_SECRET` is an environment value in `.env.prod`, not a Docker secret (SearXNG reads only the environment). It only signs SearXNG's own tokens, and the instance is unreachable from outside the `search` network.
- The `search` network is not `internal` (SearXNG needs internet egress), so a compromised SearXNG could call out; it cannot reach Postgres, Redis or Temporal. Wikipedia is not in the engine list (needs a contact URL).
- Searching sends query text to duckduckgo, brave and mojeek.

## Completion record

- Commit hash: _see the final commit of branch `adr/021-web-search`_
- Result: READY (pending owner approval), with the two unticked acceptance items above
