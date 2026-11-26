# ADR-016: Execution logs and observability

- **Status:** Implemented (pending approval)
- **Phase:** 5 – Safety and Automation
- **Priority:** High
- **Depends on:** ADR-011
- **Gate:** Previous ADR must be READY with all acceptance tests passing before this one starts.

## Decision

Provide workflow- and node-level history, structured logs, token/cost metrics, trace IDs and real-time updates via SSE or WebSockets.

## Context

Users must inspect every agent action; operators need debuggability.

## Alternatives considered

- Logs only in external tooling: rejected, users need in-product views.

## Consequences

- + Transparency and debugging.
- - Storage growth; redaction requirements.

## Scope (requirements)

- Execution and node history; durations; structured logs; failure reasons; retry history.
- Token usage; estimated cost; trace IDs.
- Real-time updates.

## Acceptance tests

- [x] Logs correlate with executions; node status correct; useful failure info.
- [x] Secrets redacted; real-time delivery; pagination; organization isolation.

## Implementation notes

Full description: [docs/architecture/observability.md](../architecture/observability.md).

- Migration `0006` (down_revision `0003`; to be linearized at merge): `workflow_executions.trace_id` and the append-only `execution_events` table (identity `seq` cursor, composite org FK, immutability triggers).
- Worker: `PostgresExecutionStore` writes a structured event in the same transaction as each state change; errors, step details and events are redacted before storage. `ExecutionRequest.trace_id` -> `ExecutionRef` -> `NodeContext`; step details carry `trace_id`. No interpreter change, no new port method.
- Agent runtime: `Agent.run(..., trace_id=)` gives each LLM call the correlation id `<trace_id>:<n>` and records them in `AgentUsage.correlation_ids`.
- Fixes after review (`fix/observability-billing`): stream tokens are single use (`jti`) and streams are capped per user/organization (migration `0010`, table `execution_stream_connections`, HTTP 429 `too_many_streams`); redaction hardened (corpus test `test_redaction_hardening.py`); per-execution event cap, event size cap and a purge function (migration `0010` lets only a transaction that sets `agentflow.purge_execution_events` delete events); failed agent attempts record their usage (`NodeExecutionError.details` -> `fail_step(details=)`); usage counters are sanitized when written and read.
- Shared: `agentflow_execution.redact` / `redact_text` (central, tested), `new_trace_id`, `valid_trace_id`.
- API: history list, detail with durations/failure reason/usage, `/steps` (retry history), `/logs`, `POST /stream-token`, `GET /stream` (SSE). Cursor pagination, org isolation (404), redaction on every response, `X-Trace-Id` on every execution route.
- SSE auth for EventSource: short-lived (60 s) stream token in the query string, bound to user/org/execution, separate issuer/audience, membership re-checked at connect; bearer also accepted. Documented in the architecture doc.
- Existing test edited: `test_authorization_matrix.py` now lists the stream route as authenticated by its own token (a bearer-only assertion otherwise failed).

## Test results

Actual runs from the worktree (Postgres :5433):

- Full `uv run pytest`: 544 passed.
- Seam 1 (history/query API) and seams 3-4 on the API, `apps/api/tests/db/test_execution_observability.py`: 21 passed.
- Seam 2 `packages/execution-contract/tests/test_redaction.py`: 5 passed; worker redaction of stored errors/events in `apps/worker/tests/persistence`.
- Seam 4 worker side: `apps/worker/tests/persistence` 9 passed (3 new: ordered events with trace id and retry attempts, redacted failure reasons, agent usage/correlation ids); `packages/agent-runtime/tests/test_usage_tracking.py` 2 new tests (28 passed in package).
- Migration drift test and up/down round trip (`test_migrations.py`): 7 passed.
- `ruff check`, `ruff format --check`: clean. Both `make typecheck` mypy runs (with `packages/execution-contract/tests` added): no issues. `lint-imports`: 10 contracts kept. `pnpm lint/typecheck/test`: pass (70 tests). madge: no cycles.
- `make test-infra` not run: no Docker files changed.

Process note: tests of a seam were written before its implementation and shown red (import/column errors) but the API observability tests were written as one file, then implemented slice by slice, rather than one test at a time. SSE is tested with an injected poll sleep that advances the "worker" deterministically; it is not tested against a real concurrent worker.

## Known limitations

- Failed agent attempts record the usage the agent runtime reports in the error (tool denied, timeout, provider failure). Tokens of a model reply that failed schema validation are not reported by the runtime (`LLMStructuredOutputError` carries no usage) and are still missing; attempts that never report back (killed worker, activity timeout) have no usage either.
- SSE polls the table (0.5 s) per open stream; no LISTEN/NOTIFY. Each stream holds a thread-pool slot per poll only, not a connection. Concurrent streams are capped per user (5) and organization (50) by rows in `execution_stream_connections`; a slot lost to a crashed process frees itself after `stream_max_seconds` + 30 s.
- A stream token is in the URL and may appear in access logs, but it is single use (its `jti` is recorded when the stream opens), so a leaked URL cannot open another stream; a reconnect needs a new token and `?last_event_id=`. A bearer-authenticated stream has no token to replay.
- `execution_events` is capped at 1000 events per execution (then one "events truncated" marker, nothing more; state stays in the execution and step rows), `data` at 8 KB (replaced by a marker that keeps `status`) and messages at 1000 characters. Retention is `PostgresExecutionStore.purge_execution_events` (default 30 days, finished executions only): it is a function, no scheduler calls it yet, so someone must run it (cron or a Temporal schedule). Events exist only for executions run by this version of the worker (older rows have none). The cap is checked per insert without a lock, so concurrent writers may overshoot it by a few events.
- Step `input`/`output` is user data redacted by key/pattern heuristics (now including `key`, `pwd`, `jwt`, session ids, signatures, `Basic` headers, `key=`/`sig=` query parameters, `name: value` text, bytes; depth, string and container size are bounded and fail closed), not guaranteed to catch every secret format. A secret in a free-text value under an innocent key is still only caught by the text patterns; long strings are truncated to 64 KB and containers to 10,000 items in redacted output.
- Trace ids are an application convention (`X-Trace-Id`), not OpenTelemetry/W3C `traceparent`; Temporal's own trace context is not linked.
- List endpoint reports usage via one extra query per page.

## Completion record

- Commit hash: _see final report_
- Result: READY
