# ADR-012: Tool registry and permissions

- **Status:** Implemented (pending approval)
- **Phase:** 4 – Execution Engine
- **Priority:** Critical
- **Depends on:** ADR-010, ADR-011
- **Gate:** Previous ADR must be READY with all acceptance tests passing before this one starts.

## Decision

Every executable capability is a registered, typed, permission-checked tool registered only via trusted application code.

## Context

Prevents agents and generated workflows from performing unauthorized actions.

## Alternatives considered

- Dynamic user-defined tools: rejected for MVP.

## Consequences

- + Central enforcement and audit.
- - New capabilities require code changes.

## Scope (requirements)

- Tool metadata, input and output schemas.
- Organization-level permissions and execution-level authorization.
- Timeouts, invocation logs, idempotency, mock tools.
- Initial tools: HTTP (destination restricted), text transform, JSON extraction, email search, email summarization, calendar lookup.

## Acceptance tests

- [x] Registration; input/output validation; unauthorized invocation.
- [x] Organization isolation; timeout; idempotency; audit log; network restrictions.

## Security considerations

- No shell execution; SSRF protection; outbound allow-listing.
- Secrets never in prompts; credentials redacted from logs.
- Approval for sensitive side effects.

## Implementation notes

Architecture and the call pipeline are in [docs/architecture/tools.md](../architecture/tools.md). Summary of what exists:

- **`packages/tools` (`agentflow_tools`)**: `ToolSpec` (typed Pydantic input/output, timeout, approval flag, idempotency flag, connection kind), `ToolRegistry` (register during trusted startup, then `seal`), `ToolRunner` (the single enforcement point: tool exists, organization grant, execution authorization, input schema, approval, idempotent replay, same-organization connection, timeout, output schema, audit), `RegistryToolGateway` (the real `agentflow_agents.ToolGateway`), ports with in-memory adapters, `mock_tool`, redaction. An import-linter contract keeps it independent of `app` and `worker`.
- **Initial tools**: `http.request` (allow-list, SSRF protection, approval for non-GET/HEAD), `text.transform`, `json.extract`, `email.search` (N newest unread through the ADR-013 `MailConnector`), `email.summarize` (LLM through `agentflow_llm`, email delimited as untrusted data), `calendar.lookup` (new `CalendarConnector` interface and `MockCalendarConnector` in `agentflow_integrations`). No shell or code-execution tool exists.
- **Permissions**: migration `0004` adds `organization_tool_grants` (default deny) and `tool_idempotency_records`; API `GET/PUT/DELETE /organizations/{org}/tools[/{name}]` (members read, Admin/Owner change, audited through the existing `AuditLogRepository`). Execution-level authorization is `ToolIdentity.authorized_tools`.
- **Approval**: the flag is exposed (`ToolDescriptor.requires_approval`, per-input predicate) and enforced: a sensitive call without an `ApprovalGrant` accepted by the `ApprovalVerifier` is refused. The default verifier rejects every grant; the real mechanism is ADR-014.
- **Glue**: `action.tool` node in the ADR-005 schema (Python models, regenerated JSON Schema and TypeScript types, fixtures); ADR-007 rules `UNKNOWN_TOOL`, `INVALID_TOOL_ARGUMENTS`, `MISSING_PERMISSION` (ungranted tool), `MISSING_CREDENTIALS` through `ValidationContext.tools`; ADR-009 generator offers only enabled tools; ADR-011 worker registers `action.tool`, validates with the organization's grants in `load_plan`, runs the runner with the execution's organization and a stable idempotency key; Postgres adapters in `worker.tool_adapters`; editor catalog entry (tool name and connection fields only).
- **Infrastructure**: worker and API Dockerfiles copy the new packages and extend `PYTHONPATH`; the worker service passes the encryption, Google and `AGENTFLOW_HTTP_ALLOWED_HOSTS` settings.

Process note: slices were red before green for the registry, permissions, HTTP/SSRF, audit/idempotency, gateway, schema, validator, generator, API grants, worker execution and persistence tests. The summarize/secret-in-prompt tests and the built-in text/JSON/mail tool tests were written after the tools they cover were implemented (they passed on first run), so they are regression tests rather than red-first. A real defect was found by a test only afterwards: free-text `token=...` in audit arguments was not redacted until the Postgres audit test failed; and the compose stack found that empty-string credentials crashed the worker (fixed, with a test).

## Test results

Actual results of the final runs in this worktree (Postgres on localhost:5433, dev Temporal; DB tests use a throwaway database):

- `uv run pytest`: **663 passed** (whole repository including database and Temporal time-skipping tests). ADR-012 tests: `packages/tools` 100, tool validation rules 9, generator tools 6, API grants 12, worker end-to-end 4, worker Postgres adapters and wiring 12. The Alembic drift test and the up/down/up round trip pass with revision `0004`.
- `uv run ruff check .` and `ruff format --check .`: clean. `mypy` strict, both runs of `make typecheck` (with `packages/tools/src` and `packages/tools/tests` added to the second): no issues. `uv run lint-imports`: 11 contracts kept, 0 broken.
- `pnpm lint`, `pnpm typecheck`, `pnpm test` (17 schema + 70 web tests), `pnpm check:cycles` (madge: no circular dependency), `pnpm --filter @agentflow/web build`: all pass. The schema drift tests pass after `make schema`.
- `make test-infra` (Docker, own compose project): **53 passed, 1 failed**. The failure is `test_aws_local.py::test_database_backup_is_uploaded_to_local_s3`: the backup script runs `docker compose config` without a `.env` ("POSTGRES_USER must be set") and this worktree has no `.env`. It is unrelated to this change; every Docker-stack test including the `worker` container health check passes with the new Dockerfiles. (An earlier run exposed the empty-credentials worker crash described above.)

Not exercised: a real Gmail mailbox, a real LLM, and real outbound HTTP (all fakes, mock transports and `MockProvider`).

## Known limitations

- Approvals are implemented by ADR-014. The runner checks the idempotent replay BEFORE the single-use approval grant, so a retry after a crash (side effect done, result stored, grant consumed) replays the stored result instead of failing with `ToolDenied`. A crash between consuming the grant and storing the result is not covered: the retry is denied and the side effect may or may not have happened (documented in ADR-014).
- The `http.request` allow-list is one deployment-wide setting of the worker (`AGENTFLOW_HTTP_ALLOWED_HOSTS`), not per organization; an organization grant is still required to use the tool at all.
- `agent.llm` nodes still run with no tools (`allowed_tools=[]`): their config has no field to request tools. `RegistryToolGateway` is implemented and tested through the real agent runtime but not yet wired to a node type.
- Worker invocations are written to `audit_logs` by the worker's own SQLAlchemy Core adapter (the worker may not import the API's `AuditLogRepository`); the API-side grant changes use the repository. Audit rows carry the execution and node in `details` (not in `resource_id`).
- Idempotency is check-then-run: two concurrent calls with the same key can both run before the first result is stored (the store keeps the first result). Temporal runs one attempt of a node at a time, so this matters only for concurrent direct callers. Idempotency records expire after 7 days (`PostgresIdempotencyStore(ttl=...)`: an expired record is no longer replayed, is replaced by the next call with that key and is purged in small batches on every write; `purge_expired()` removes all). Stored results are redacted before they are persisted, so a replay after a crash returns the redacted copy (secret-looking fields show `[REDACTED]`); the first, live result is unaffected.
- Audit arguments and approval requests redact by header allow-list (only `Accept*`, `Content-Type`, `Cache-Control`, conditional and `User-Agent` headers keep their value; every other header value is `[REDACTED]`) and by secret-looking keys and text, including JSON bodies held in strings. Free-text secrets in a plain-text body that match no pattern are not detected. Approvers therefore do not see custom header values.
- A redirect to a different host drops the request body and every header outside that allow-list; the method is kept (a POST is re-sent without a body to the allow-listed host).
- `netguard` blocks `::/96`, integer/octal/hex IPv4 spellings and decodes IDN hosts to punycode; DNS names are still resolved by the system resolver at call time and pinned for the connection.
- Connection checks are by kind and provider (`mail`: gmail, mock; `calendar`: mock_calendar); the scopes of a connection are not compared with the tool. There is no real Google Calendar connector.
- `email.search` relies on Gmail returning unread mail newest first and additionally sorts the returned window by date; it was only tested against the mock and the existing Gmail fake. Summaries are model output derived from untrusted text; prompt injection is contained (data block, constant system prompt, schema-validated reply, no tools) but cannot be ruled out. Summaries run one LLM call per message sequentially, capped at 10 messages per call (`email.search` is capped at 10 as well). Their tokens and cost are reported by the tool (`ToolRunner.run_metered` -> `ToolRun.usage`) and written by the `action.tool` handler into the step's `details` (`llm_calls`, `prompt_tokens`, `completion_tokens`, `estimated_cost_usd`), so observability (ADR-016) and quota metering (ADR-017) include them. As for agent steps, the token budget is checked at run start only (a run may overshoot), and the usage of a failed or retried attempt is not recorded; a replayed call incurs none.
- The editor can add and configure an `action.tool` node (tool name, connection) but cannot edit its `arguments` object or list the available tools; use the API or JSON. The generator's keyword backstop still warns that email is unsupported even though email tools now exist.
- `ValidationContext()` without tools marks every `action.tool` node `UNKNOWN_TOOL`; callers must pass the catalogue (the API and the worker do).
- `test_aws_local.py::test_database_backup_is_uploaded_to_local_s3` needs a `.env` and fails in a worktree without one (see test results).

## Completion record

- Commit hash: see the final report (recorded after the commit; a commit cannot contain its own hash)
- Result: READY
