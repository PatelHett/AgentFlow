# Tool registry and permissions (ADR-012)

Every executable capability is a registered, typed, permission-checked tool. Tools are code, registered only by trusted application startup code. Workflows, agents and users can name a tool but never define one. Shared uv package `packages/tools` (import name `agentflow_tools`); an import-linter contract forbids it from importing `app` or `worker`.

## Pieces

| Where                                                       | What                                                                                                                                  |
| ----------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------- |
| `agentflow_tools.spec`                                      | `ToolSpec` (name, Pydantic input/output models, handler, timeout, approval flag, idempotency flag, connection kind), `ToolDescriptor` |
| `agentflow_tools.registry`                                  | `ToolRegistry`: `register` (during startup), `seal`, `get`, `describe_all` (JSON Schemas for validator, generator, API)               |
| `agentflow_tools.runner`                                    | `ToolRunner`: the single enforcement point (`run`, `authorize`, `record`)                                                             |
| `agentflow_tools.gateway`                                   | `RegistryToolGateway`: the `agentflow_agents.ToolGateway` backed by the runner                                                        |
| `agentflow_tools.ports`                                     | Ports: `ToolPermissions`, `AuditSink`, `IdempotencyStore`, `ConnectionResolver`, `ApprovalVerifier` plus in-memory adapters           |
| `agentflow_tools.builtin`                                   | `default_tool_registry(BuiltinDependencies)`: the sealed set of built-in tools                                                        |
| `agentflow_tools.netguard`, `http_tool`                     | Destination allow-list and SSRF protection; `http.request`                                                                            |
| `agentflow_tools.web_fetch`, `web_extract`                  | `web.fetch` (ADR-022): public-host policy on the same netguard, limits, `WebFetchLimiter`, HTML-to-text extraction                    |
| `agentflow_tools.text_tools`, `mail_tools`, `calendar_tool` | `text.transform`, `json.extract`, `email.search`, `email.summarize`, `calendar.lookup`                                                |
| `agentflow_tools.redaction`                                 | Credential redaction for audit records and error text                                                                                 |
| `agentflow_tools.web_search`                                | `web.search` (ADR-021): `SearchProvider` port, `SearxngProvider`, `MockSearchProvider`, result clean-up, cache and budget ports       |
| `worker.search_redis`                                       | Redis adapters of the search cache and the per-Execution search budget                                                                |
| `agentflow_tools.testing`                                   | `mock_tool(...)`: canned output, recorded calls                                                                                       |
| `worker.tool_adapters`, `worker.tool_wiring`                | Postgres adapters (grants, `audit_logs`, idempotency, connections) and the trusted wiring of the worker's runner                      |
| `app.services.tools`, `app.api.tools`                       | Org-level grants API and the tool catalogue given to the validator and the generator                                                  |

## Built-in tools

| Tool              | Side effects | Connection | Notes                                                                                                                                                                                                               |
| ----------------- | ------------ | ---------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `http.request`    | write        | none       | Allow-listed hosts only. GET/HEAD run freely; POST/PUT/PATCH/DELETE need an approval grant. Idempotent.                                                                                                             |
| `text.transform`  | none         | none       | uppercase, lowercase, trim, truncate, word_count                                                                                                                                                                    |
| `json.extract`    | none         | none       | Path like `items[0].name`; pure dict/list traversal, segments starting with `_` rejected                                                                                                                            |
| `email.search`    | read         | mail       | The N (1..20, default 5) newest unread messages through the ADR-013 `MailConnector` (Gmail is read-only)                                                                                                            |
| `email.summarize` | none         | none       | One LLM call per message through an `LLMProvider`; email text is untrusted data                                                                                                                                     |
| `calendar.lookup` | read         | calendar   | Events in a window through the `CalendarConnector` interface (`MockCalendarConnector` only; no Google Calendar yet)                                                                                                 |
| `web.search`      | read         | none       | Web search through a Search Provider (ADR-021, below). Egress Tool; results are untrusted                                                                                                                           |
| Tool              | Side effects | Connection | Notes                                                                                                                                                                                                               |
| ----------------- | ------------ | ---------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `http.request`    | write        | none       | Allow-listed hosts only. GET/HEAD run freely; POST/PUT/PATCH/DELETE need an approval grant. Idempotent.                                                                                                             |
| `web.fetch`       | read         | none       | Any PUBLIC web page, GET only, ports 80/443 ([ADR-022](../adr/ADR-022-safe-public-web-fetching.md)). Output is untrusted (`trust: untrusted`). An EGRESS tool. Switched off per organization by revoking its grant. |
| `text.transform`  | none         | none       | uppercase, lowercase, trim, truncate, word_count                                                                                                                                                                    |
| `json.extract`    | none         | none       | Path like `items[0].name`; pure dict/list traversal, segments starting with `_` rejected                                                                                                                            |
| `email.search`    | read         | mail       | The N (1..20, default 5) newest unread messages through the ADR-013 `MailConnector` (Gmail is read-only)                                                                                                            |
| `email.summarize` | none         | none       | One LLM call per message through an `LLMProvider`; email text is untrusted data                                                                                                                                     |
| `calendar.lookup` | read         | calendar   | Events in a window through the `CalendarConnector` interface (`MockCalendarConnector` only; no Google Calendar yet)                                                                                                 |

There is no shell, file or code-execution tool, and no way to add one without a code change.

## Call pipeline (`ToolRunner.run`)

1. The tool must exist in the sealed registry (else `UnknownToolError`, audited as denied).
2. **Organization grant**: the tool must be enabled for the execution's organization (default deny).
3. **Execution authorization**: `ToolIdentity.authorized_tools`. The worker passes exactly the tool named by the validated `action.tool` node; an agent gateway passes the execution's set.
4. Input validated by the tool's Pydantic model (`extra="forbid"`; errors name fields, never echo values).
5. **Approval**: a tool (or, for `http.request`, a method) flagged as a sensitive side effect is refused unless the request carries an `ApprovalGrant` that the `ApprovalVerifier` accepts for this tool and these exact arguments (SHA-256 digest). ADR-014 supplies the mechanism: the worker wires `PostgresApprovalVerifier`, which consumes a single-use grant bound to organization, execution, tool and arguments digest (see [approvals](approvals.md)). Without a verifier the runner still rejects every grant.
6. **Idempotency**: for tools marked idempotent and calls carrying a key, a stored result with the same arguments is returned without running the handler (audited as `replayed`); the same key with different arguments raises `IdempotencyConflictError`. Failures are never stored, so a retry runs again. The worker derives the key `<execution id>:<node id>`, stable across Temporal retries.
7. **Connection**: tools needing a connection get one resolved for the request's organization only (kind `mail` or `calendar`); a connection id of another organization, a revoked or expired one, or one of the wrong kind raises `ConnectionUnavailableError`.
8. Handler runs under `asyncio.timeout(spec.timeout_seconds)`; output must be an instance of the output model.
9. The attempt is appended to the audit trail whatever the outcome (`succeeded`, `denied`, `failed`, `timed_out`, `replayed`). If the audit record cannot be written the call fails (retryable).

## Network and secret safety

- `http.request` is configured by trusted code with an `HttpPolicy`: allowed hosts (exact or `*.suffix`), schemes (default https only), ports (80, 443), redirects (3), response size (1 MB), timeout (10 s). The worker reads hosts from `AGENTFLOW_HTTP_ALLOWED_HOSTS`; empty means no destination.
- Checks per hop, including every redirect: scheme, no `user:pass@`, port, allow-list, then the resolved addresses. Every address must be public: private, loopback, link-local (including the 169.254.169.254 metadata address), carrier-grade NAT, multicast, reserved and unspecified addresses are blocked, with IPv4-mapped and NAT64 IPv6 forms unwrapped. A literal IP is blocked even if someone allow-lists it.
- **DNS rebinding**: the name is resolved once, validated, and the connection goes to that validated address (Host header and TLS SNI keep the original name). There is no second lookup to poison. `trust_env=False` so a proxy from the environment cannot bypass the pinning. `Host` and hop-by-hop headers cannot be set by callers; `Authorization`/`Cookie` are dropped when a redirect changes host.
- **`web.fetch` (ADR-022)** reuses the same `validate_destination` with `HttpPolicy(allow_any_public_host=True)` (the flag defaults to False, so `http.request` is unchanged). Rules: GET only; `http`/`https`; ports 80 and 443; no userinfo; URL at most 2,048 characters; no caller headers, cookies or credentials (fixed `User-Agent: AgentFlow-Fetch/1.0`, a fresh client per fetch, no cookie jar). Every hop (first URL and each of at most 3 redirects) is validated and pinned to its resolved address; `https` to `http` redirects and forbidden redirect targets raise `FetchRedirectError` before any connection. Response: content type in `text/html`, `text/plain`, `text/xml`, `application/xhtml+xml`, `application/json`, `application/xml`; 2 MiB cap enforced while streaming on the raw AND the decompressed bytes (gzip/deflate decoded with a bounded `max_length`, so a decompression bomb is cut off at the cap); `Content-Length` over the cap refused early; 10 s total including redirects. HTML is parsed with the standard-library parser, never executed: `script`, `style`, `noscript`, `template`, `iframe`, comments, hidden elements (`hidden`, `aria-hidden`, inline `display:none`) and hidden inputs are dropped; control and bidi/zero-width characters are stripped; text is truncated to 20,000 characters (`truncated: true`). Limits: 20 fetches per Execution, 10 per minute per registered domain per organization, 20 concurrent per worker (`WebFetchLimiter`, in process).
- **`web.fetch` output is Untrusted Content** (ADR-031): `{final_url, status, content_type, text, truncated, bytes_read, fetched_at, trust: "untrusted", source: "web"}`. Whoever builds a prompt from it must put `text` only inside an `<untrusted source="web">` block. `web.fetch` is an EGRESS tool (the URL leaves the platform); `ToolSpec` has no egress field yet, so ADR-031's separation rule must list it by name (`WEB_FETCH_TOOL_NAME`).
- **Organization switch**: the existing grant. Enabling the tool is the existing Owner/Admin grant (a Grant is still required, as for every tool); revoking it (`DELETE /organizations/{org}/tools/web.fetch`) switches `web.fetch` off, validation then reports `MISSING_PERMISSION` and run time raises the usual denied error (`ToolDenied` in the worker). No new table or setting was added.
- Secrets: connection tokens live only in `ResolvedConnection` (`repr=False`), reach only the connector, are never part of tool arguments, outputs or prompts. `email.summarize` builds its prompt from the email alone.
- Redaction: audit arguments and reasons pass through `redact` (sensitive key names, `Bearer`/`Basic` values, `sk-`/`ya29.` tokens, `token=`/`password:` assignments, secrets in URL queries; long strings truncated). Handler exceptions are reported by type name only.
- **Email is untrusted**: `email.search` marks messages `content_trust: "untrusted"`. `email.summarize` puts the sender, subject and body only in the user message inside `<email_data>` tags, neutralizes any `<email_data` text inside the email so it cannot close the block, keeps a constant system prompt that says the content is data, validates the reply against `{"summary": str}` and drops everything else. The summarizer has no tools to call.

## Organization-level permissions

Revision `0004` adds `organization_tool_grants` (organization, tool name, granted by; unique per organization and tool; `updated_at` trigger) and `tool_idempotency_records` (organization, tool, key, request hash, result; unique per organization, tool and key). Default deny: a tool without a grant row is unavailable to the organization.

| Method and path                            | Role         | Purpose                                              |
| ------------------------------------------ | ------------ | ---------------------------------------------------- |
| `GET /organizations/{org}/tools`           | any member   | Catalogue with `enabled`, flags and the input schema |
| `PUT /organizations/{org}/tools/{name}`    | Admin, Owner | Enable a registered tool (idempotent, audited)       |
| `DELETE /organizations/{org}/tools/{name}` | Admin, Owner | Disable it (audited as `tool.disabled`)              |

Unknown tool names are `404`; another organization's id is `404`.

## Workflow integration

- **Schema (ADR-005)**: node type `action.tool`, config `{tool, arguments, connection_id?}`. An argument value is a literal or `{"expr": "<expression>"}`, evaluated by the worker's whitelisted expression evaluator over the upstream data (`messages` below).
- **Validator (ADR-007)**: `ValidationContext.tools` (`ToolInfo`: name, JSON Schema, `granted`, accepted connection providers) lets the engine report `UNKNOWN_TOOL`, `INVALID_TOOL_ARGUMENTS` (literal arguments only, values never echoed), `MISSING_PERMISSION` (tool not enabled for the organization) and `MISSING_CREDENTIALS` (connection missing, unknown or of the wrong provider). A workflow with tool nodes validated against an empty context is invalid.
- **Generator (ADR-009)**: `action.tool` is in the node catalogue only when the organization has at least one enabled tool; the prompt lists exactly those tools, and a proposal naming any other tool (or setting `connection_id`) is rejected as invalid model output.
- **Executor (ADR-011)**: the worker registers `action.tool` when it has a `ToolRunner`. `load_plan` validates with the registered tools and the organization's grants, so a version using a tool the organization has not enabled fails with `WorkflowInvalid` before anything runs. `execute_node` calls the runner with the execution's organization, system actor, node id and idempotency key; a denied tool is a non-retryable `ToolDenied`, other failures are `ToolFailed` (retryable for timeouts and provider outages). The node output is the tool's output; a tool that calls a model (`email.summarize`) also reports its usage, which the handler writes into the step `details` (`llm_calls`, `prompt_tokens`, `completion_tokens`, `estimated_cost_usd`) so dashboards, usage totals and token quotas include it. Order of checks in the runner: grant, authorization, input, idempotent replay, approval, connection, execution.
- **Agents (ADR-010)**: `RegistryToolGateway(runner, identity)` serves one agent run. The runtime audits each attempt through `gateway.audit`, so `invoke` runs with `audit=False` and every attempt is recorded exactly once (actor `agent`, node id = agent name). The worker's `agent.llm` node still passes no tools (`allowed_tools=[]`); the config has no field to request any.

Example (the target use case):

```json
{"type": "trigger.manual"}
{"type": "action.tool", "config": {"tool": "email.search", "connection_id": "<gmail connection>", "arguments": {"limit": 5}}}
{"type": "action.tool", "config": {"tool": "email.summarize", "arguments": {"messages": {"expr": "messages"}}}}
```

## Audit trail

Worker invocations append to `audit_logs` (`action` = `tool.<outcome>`, `resource_type` `tool`, `actor_type` `system` or `agent`, `details` with tool, outcome, execution id, node id, reason, redacted arguments, connection id, idempotency key, duration). The table's triggers keep it append-only. Grants and revocations in the API use the existing `AuditLogRepository` (`tool.enabled`, `tool.disabled`).

## Approvals and stored data

A sensitive call (`http.request` other than GET/HEAD) needs a single-use approval grant. The approver is shown the complete arguments (credentials redacted, nothing truncated) with the digest and size of the full arguments; arguments above 64 KiB are refused (`ApprovalArgumentsTooLargeError`). Audit arguments and stored idempotency results are redacted before persistence (header allow-list, secret keys and text, JSON bodies); idempotency records expire after 7 days and are purged. A cross-host redirect drops the body and non-safe headers.

## Configuration

Worker: `AGENTFLOW_ENCRYPTION_KEYS`, `AGENTFLOW_GOOGLE_CLIENT_ID/SECRET` (Gmail refresh), `AGENTFLOW_HTTP_ALLOWED_HOSTS`, plus the existing database and OpenAI settings (summarization uses the same `LLMProvider` as `agent.llm`).

## Tests

`packages/tools/tests` (four seams: registry and validation, permissions and isolation, network and secret safety, audit and idempotency, plus the agent gateway), `packages/workflow-validation-py/tests/test_tool_rules.py`, `packages/workflow-generator/tests/test_generator_tools.py`, `apps/api/tests/db/test_tool_grants.py`, `apps/worker/tests/test_tool_execution.py` (target use case on Temporal's time-skipping environment) and `apps/worker/tests/persistence/test_tool_persistence.py` (real Postgres adapters), `apps/worker/tests/persistence/test_tool_usage_metering.py` (summarize usage in step details, organization totals and quota, end to end) and `packages/tools/tests/test_netguard_addresses.py`, `test_http_secrets_and_redirects.py`. Limitations are in [ADR-012](../adr/ADR-012-tool-registry-and-permissions.md).

## `mailbox.read` (ADR-019)

`mailbox.read(limit, unread_only)` (read-only, `connection_kind="mail"`): the N newest Messages, or the N newest unread ones; `limit` 1-50 (default 5), `unread_only` default `false`; extra arguments (search, paging, sender, label) are rejected. Each body is cut at 16 KiB (UTF-8 bytes) with `truncated: true` on that message; every message carries `content_trust: "untrusted"`. It uses the new `MailConnector.list_recent(limit, unread_only)` and the existing `get_message` only. `email.search` stays registered. The tool catalogue endpoint now also returns each tool's `output_schema`, from which the editor derives Preset ports.

## Web search (ADR-021)

`web.search(query, max_results?, language?)` calls a **Search Provider** through the `SearchProvider` port (`async search(SearchRequest) -> SearchResponse`). The provider is trusted worker configuration (`AGENTFLOW_SEARCH_PROVIDER`: `searxng` (default) or `mock`); a Workflow never names one. A keyed provider is a future adapter behind the same port.

- **Input**: `query` is stripped, line breaks become spaces, control characters are removed, then 1..400 characters are required (longer is rejected, never truncated). `max_results` 1..20, default 5. `language` is optional.
- **Output**: `results` (`title` max 200, `url`, `snippet` max 500, `published_date | null`, `source_engine` as a list), `provider`, `truncated`, `partial`, `warnings` and `content_trust: "untrusted"`.
- **Clean-up** (`web_search.normalize`): http(s) URLs only and at most 2,048 characters; duplicates merge on a normalised URL (lowercase scheme and host, default port, fragment, trailing slash, `utm_*`, `fbclid`, `gclid` and a few other tracking parameters removed, remaining parameters sorted). The first result of each key is kept as it came and the other engines are added to `source_engine`.
- **Errors** (all `ToolError`s, so the runner audits them and an Agent receives them as Tool results): `SearchTimeout` (retryable), `SearchProviderUnavailable` (retryable), `SearchEngineBlocked`, `SearchProviderError`, `SearchLimitExceeded`, plus `ToolInputError`. If at least one engine answered, the results come back with `partial: true` and a warning; if every engine failed the normalised error is raised (any `blocked` wins, all `timeout` is `SearchTimeout`, else unavailable).
- **Per-Execution cap**: 10 searches (`AGENTFLOW_SEARCH_MAX_PER_EXECUTION`), checked before the cache and the provider, so cache hits count. The counter is a `SearchBudget` (Redis in the stack, memory without `AGENTFLOW_REDIS_URL`). A call without an Execution id (not produced by the worker) is not capped.
- **Short result cache**: enabled by default, per organization, keyed by the normalised `(query, language, max_results)`, TTL 10 minutes, at most 200 entries per organization, in Redis (`AGENTFLOW_SEARCH_CACHE_ENABLED=false` turns it off). Partial responses are not cached. A cache hit returns the same response and is audited with `cache_hit: true`.
- **Audit**: the runner's record carries the redacted `query` (in `arguments`), the Execution, the node, the Agent Version (`ToolIdentity.agent_version_id`, set by the agent runtime once ADR-020 exists) and the tool-reported `details`: `provider`, `result_count`, `cache_hit`; `duration_ms` is on every record. The Postgres sink stores them under `details.tool_details` and `details.agent_version_id`. The agent gateway keeps the details of an `invoke` and attaches them to the matching `audit` call.
- **Enabling per organization (Grants)**: `web.search` is in the catalogue like every tool but default-deny. An organization admin enables it with `PUT /organizations/{org}/tools/web.search` (the Tools page); the validator then accepts `action.tool` nodes naming it (`MISSING_PERMISSION` otherwise) and `ToolRunner` re-checks the Grant on every call. Editor palette presets are ADR-019's.
- **Not done here**: delimiting results in prompts and the Private/Egress labels belong to ADR-031; the Agent runtime still adds Tool results to the prompt without delimiters.

SearXNG runs as the opt-in `searxng` compose service; see [infrastructure](infrastructure.md).
`packages/tools/tests` (four seams: registry and validation, permissions and isolation, network and secret safety, audit and idempotency, plus the agent gateway), `packages/workflow-validation-py/tests/test_tool_rules.py`, `packages/workflow-generator/tests/test_generator_tools.py`, `apps/api/tests/db/test_tool_grants.py`, `apps/worker/tests/test_tool_execution.py` (target use case on Temporal's time-skipping environment) and `apps/worker/tests/persistence/test_tool_persistence.py` (real Postgres adapters), `apps/worker/tests/persistence/test_tool_usage_metering.py` (summarize usage in step details, organization totals and quota, end to end) and `packages/tools/tests/test_netguard_addresses.py`, `test_http_secrets_and_redirects.py`, `test_web_fetch.py` (ADR-022, fake resolver and mock transport only). Limitations are in [ADR-012](../adr/ADR-012-tool-registry-and-permissions.md).

## Memory tools (ADR-026)

`memory.read`, `memory.list`, `memory.write` and `memory.delete` are built-in Tools (`agentflow_tools.memory`), so palette Presets and the catalogue derive from them like any Tool (ADR-019). Storage is the `MemoryStore` port; the worker wires `PostgresMemoryStore`, and a registry built without a store (the API) describes the Tools but every call fails with `MemoryUnavailable`.

- **Scopes.** `session` lives for one Execution (deleted by `finish_execution` in the same transaction that ends it; the sweep catches a missed one). `persistent` is organization-wide, or one member's with `owner: "user"` (the member who started the Execution; a Schedule or webhook run has none: `MemoryScopeUnavailable`).
- **Approvals (owner decision).** `memory.write` and `memory.delete` carry an `approval_predicate` (`scope == "persistent"`): persistent writes and deletes are Sensitive and need an Approval; session writes do not; reads never do. Because the predicate makes the Tools Sensitive for the publish rule, an Autonomous Agent cannot hold `memory.write` or `memory.delete` (it can hold `memory.read` and `memory.list`).
- **Labels.** `memory.read` is `private_data=True` (ADR-031 separation rule); `memory.list` returns metadata only and carries no label. The runtime labels a read-back block `source="memory"` (`TOOL_SOURCES`), with the provenance inside the block.
- **Provenance** is set by the backend: Execution, Step (`node_id`), Agent Version, `written_at` and source labels. The gateway (`StepMemoryState`) keeps the labels of everything that entered the Step's context (`mailbox`, `web`, `tool_output`, labels carried by a note it read) and passes them as `ToolRequest.source_labels`; `agent_generated` is always added. The model cannot pass labels (the input model forbids unknown fields).
- **Read budget.** 32 KiB of memory content per Step (`StepMemoryState`, in both gateways): over it `MemoryReadBudgetExceeded`.
- **Audit.** `ToolSpec.audit_arguments` replaces the value with `value_size` and `value_sha256`, and renames `key` to `entry_key` (the central redaction treats a bare `key` as a credential field). The approval view applies the same rename so the approver sees namespace, key and value.
- **Typed errors** (`ToolExecutionError` subclasses, audited by class name): `MemoryDisabled`, `MemoryKeyInvalid`, `MemoryValueInvalid`, `MemoryValueTooLarge`, `MemoryQuotaExceeded`, `MemoryScopeUnavailable`, `MemoryReadBudgetExceeded`, `MemoryUnavailable`.
- **Limits** are in `agentflow_tools.memory` (key 128, namespace 64, value 8 KiB, 200 entries per namespace, 50 namespaces per owner, 200 session entries per Execution) and in `agentflow_execution.quota.Plan.max_memory_entries` (persistent entries per organization: Free 5,000, Pro 100,000).
- **Not exported.** Memory is excluded from Bundles and Templates (ADR-029 and ADR-030 must not read `memory_entries`).

Tests: `apps/worker/tests/persistence/test_memory_*.py` (real Postgres, real runner), `apps/api/tests/db/test_memory_api.py`.
