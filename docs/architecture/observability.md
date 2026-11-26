# Execution logs and observability (ADR-016)

Users can inspect every execution: history, per-step attempts, durations, failure reasons, structured logs, token usage and estimated cost, trace ids, and live updates.

## Data

| Where                                      | What                                                                                                                                                                      |
| ------------------------------------------ | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `workflow_executions` (+ `trace_id`)       | status, started/finished (duration), `error` (failure reason)                                                                                                             |
| `execution_steps`                          | one row per node _attempt_ (retry history), `error`, `details` JSONB (usage, cost, LLM correlation ids, trace id)                                                         |
| `execution_events` (new, migration `0006`) | append-only structured log: `seq` (identity, the cursor), `kind` (`execution.status`, `step.status`, `log`), `level`, `message`, `data`, `node_id`, `attempt`, `trace_id` |

`execution_events` follows ADR-003: `organization_id`, composite FK `(execution_id, organization_id)` to `workflow_executions`, `forbid_modification()` triggers (UPDATE, DELETE, TRUNCATE rejected). Index `(organization_id, execution_id, seq)`.

## Who writes events

The worker's `PostgresExecutionStore` appends an event in the same transaction as every state change (execution started/finished, step started/completed/failed/closed/skipped), so an event is visible exactly when its state is. Duplicate activity deliveries do not duplicate events (events are only written when the row actually changed). Step completion events carry the agent usage. No interpreter or workflow change: the activities already call the store port.

## Trace ids

`X-Trace-Id` (32 hex chars) is accepted on API requests if well formed, otherwise generated, and always echoed in the response. `POST /executions` stores it on the execution, writes it into the audit log details and passes it in `ExecutionRequest.trace_id`; the workflow puts it on `ExecutionRef` so every activity sees it; step `details.trace_id` and each event carry it. The agent runtime gives each LLM call the correlation id `<trace_id>:<n>` and returns the ids in `usage.correlation_ids`, stored as `details.llm_correlation_ids`. A single trace id therefore joins API request, execution row, Temporal activities, events, and provider logs.

## Redaction

`agentflow_execution.redact` (pure, tested with a corpus of realistic secrets) replaces values under secret-like keys (password, pwd, secret, token, jwt, key, api key, authorization, credential, cookie, private key, session id, signature, sig...) and masks secrets in free text (bearer and `Basic` credentials, JWTs, `sk-` keys, URL credentials, `name=value` and `name: value` forms such as `password: hunter2`, `key=`/`sig=`/`X-Amz-Signature=` query parameters). `bytes`, `bytearray` and `memoryview` values are replaced; sets are walked. It fails closed on size: nesting deeper than 16 is replaced, strings are cut at 64 KB (the tail is never inspected or returned) and containers at 10,000 items. With `email_bodies=True` message body keys (`body`, `html_body`, `text_body`, `raw_email`, `snippet`) are also dropped.

- Write time (worker): error details, step `details` and all events are redacted before storage; events also drop email bodies.
- Read time (API): execution/step `input`, `output`, `error`, and every event are redacted again, so data written by other code paths cannot leak. Step `output` is stored raw because downstream nodes consume it; it is redacted only in responses.

## API (all under `/organizations/{org}/executions`)

| Endpoint                  | Notes                                                                                                                          |
| ------------------------- | ------------------------------------------------------------------------------------------------------------------------------ |
| `GET /`                   | history, newest first; filters `status`, `workflow_id`; cursor pagination (`limit` 1-200, `cursor`)                            |
| `GET /{id}`               | detail with `duration_ms`, `failure_reason`, `trace_id`, aggregated `usage`, all steps (attempts) with per-step duration/usage |
| `GET /{id}/steps`         | paginated, `node_id` filter gives one node's retry history                                                                     |
| `GET /{id}/logs`          | paginated structured logs (`level`, `node_id` filters); cursor is the event `seq`                                              |
| `POST /{id}/stream-token` | exchange bearer token for a stream token                                                                                       |
| `GET /{id}/stream`        | Server-Sent Events                                                                                                             |

Cursors are opaque, keyset based (`created_at,id` or `seq`), stable under inserts; a cursor this server did not issue is a 422. Roles: any member with `execution:read` (viewer and up). Another organization's execution is a 404 on every endpoint.

Usage: step usage comes from `details` (`llm_calls`, tokens, `estimated_cost_usd` as a decimal string). `agent.llm` and `action.tool` steps that call a model (`email.summarize`) both write it. Execution usage is the sum; `cost_complete` is false if any call used a model with no known price (cost then covers only priced calls).

## Real-time updates (SSE)

The stream tails `execution_events`: one frame per event, `id: <seq>`, `event: <kind>`, `data:` the redacted event JSON (including `status`). It ends with `event: end` once the execution is terminal and drained, or with `end` + `reconnect: true` after `AGENTFLOW_STREAM_MAX_SECONDS` (900). `Last-Event-ID` (or `?last_event_id=`) resumes. Keep-alive comments every 15 s. Polling interval is `AGENTFLOW_STREAM_POLL_INTERVAL_SECONDS` (0.5).

Auth: a browser `EventSource` cannot send an `Authorization` header, so a client calls `POST .../stream-token` (normal bearer auth, `execution:read`) and opens `GET .../stream?stream_token=...`. The token is an HS256 JWT bound to user, organization and execution, with its own issuer and audience (an access token cannot open a stream, a stream token cannot call the API), valid for `AGENTFLOW_STREAM_TOKEN_TTL_SECONDS` (60), checked only when the stream opens; membership and role are re-checked then. Non-browser clients may use a bearer token directly. Because the token is in the URL it can appear in access logs: it is short lived, single-purpose and **single use**. It carries a `jti`; opening a stream records it (unique) in `execution_stream_connections`, so replaying the URL is a 401.

**Concurrency cap.** Each open stream holds a row in `execution_stream_connections` (migration `0010`) until it closes (also on client disconnect) or its `expires_at` (`stream_max_seconds` + 30 s) passes. Opening a stream is decided under a per-organization advisory lock: above `AGENTFLOW_STREAM_MAX_PER_USER` (5) or `AGENTFLOW_STREAM_MAX_PER_ORG` (50) the answer is HTTP 429 `{"code": "too_many_streams"}` with `Retry-After`. A request refused by the cap does not use up its token.

## Operations

Events are bounded: at most 1000 per execution (the 1001st is a final `log` event with `data.truncated = true` and no more are written), `data` at 8 KB (an oversized payload is replaced by `{"status"?, "data_truncated": true, "original_bytes": n}`), messages at 1000 characters.

Retention: `PostgresExecutionStore.purge_execution_events(retention_days=30)` deletes events older than the retention of executions that have finished (running executions keep theirs) and returns the count. `execution_events` stays append-only for everything else: the guard trigger refuses UPDATE and TRUNCATE, and refuses DELETE unless the transaction set `agentflow.purge_execution_events = 'on'`, which only the purge does. Nothing schedules the purge yet.

Failed attempts: when an agent step fails, the usage the runtime accumulated (LLM calls, tokens, cost, correlation ids) is stored in the failed step's `details` and in its event, so totals (execution usage, monthly token quota) include failed and retried attempts. Usage counters are stored and read as whole non-negative numbers.

Evaluator attempts (ADR-027): a Step with an Evaluator keeps `details.evaluation` (outcome, verified flag and every Agent attempt and Evaluator call with attempt number, phase, tokens, model, Agent Version id and Tool calls); the step detail returns it redacted. `details` usage is the sum of every call the delivery made, failed or not, so quotas and history agree.

Events grow with executions (storage growth is the stated trade-off); there is no retention job yet.

## Structured logs in production (ADR-018)

With `AGENTFLOW_ENVIRONMENT=production` (or `AGENTFLOW_LOG_JSON=true`) the API and the worker write one JSON object per line to stdout (`agentflow_execution.json_logging`): `ts`, `level`, `logger`, `service`, `message`, `trace_id` when one is bound, and structured fields.

- **API:** `RequestLogMiddleware` takes the caller's well-formed `X-Trace-Id` or generates one, binds it for the request, echoes it on every response (also errors) and writes one `agentflow.api.access` line (`method`, `path` without the query string, `status`, `duration_ms`). uvicorn's access log is disabled because it prints query strings (stream tokens, OAuth state), and `httpx`/`httpcore` INFO logs are silenced for the same reason. An unhandled exception is logged with its trace id and answered with a generic 500.
- **Worker:** each node activity binds the execution's trace id and logs `node started/completed/failed/waiting for approval` with `execution_id`, `node_id`, `node_type`, `attempt` (and `duration_ms` or `error_type`). Payloads, inputs and outputs are never logged.
- **Join:** the same trace id appears on the API access line, the execution row, the worker's node lines and the LLM correlation ids, so `docker compose logs api worker | grep <trace id>` reconstructs a request.
- **No secrets:** structured fields go through `redact()`, message text and exception traces are masked (bearer tokens, JWTs, URL credentials, `key=value`), and the process registers its own secret values (signing key, DB password, webhook secret, encryption keys) for exact masking. Tests: `test_json_logging.py`, `hardening/test_request_logging.py`, `test_security_attacks.py::test_a_busy_session_never_writes_a_secret_to_the_logs`, `test_worker_logging.py`, and the live stack's log checks.
- Docker rotates the container logs (`json-file`, 10 MB x 3 per container). There is no log shipping or alerting: an operator reads `docker compose logs`.

## Timeline and inspector: API additions and live following (ADR-032)

**Summary and detail forms (no migration).** `GET /{id}` is now the summary form: `steps` holds at most 1,000 `StepSummary` rows without `input`/`output` (loaded without those columns; sizes come from `octet_length`), plus `steps_total`, `last_event_seq` and `playground`. `last_event_seq` is read **before** the Steps, so every event at or below it is reflected in them: a client resumes its stream from it and ignores older events for Steps. `GET /{id}/steps/{step_id}` is the detail form (redacted `input`/`output`, `tool_calls`, `agent_version_id`, `settings_snapshot`); a payload over 64 KiB is not inlined: `input`/`output` is null, `*_bytes` is the UTF-8 size and `*_preview` holds the first 64 KiB of its JSON text. `GET /{id}/steps/{step_id}/payload?part=input|output|error` returns the full redacted content (413 above 8 MiB). `GET /{id}/steps` pages use the same 64 KiB rule. A Step of another organization or Execution answers the same 404 as a missing one.

**Step additions** are read from the Step's `details` JSON (the worker owns the writes): `model`, `skip_reason`, `parent_step_id`, `iteration_index`, `iteration_total` (ADR-024 fills these), `tool_calls` (`name`, `arguments`, `result`, `error`, `duration_ms`, `would_have_called`, `approval_state`; redacted on read), `agent_version_id`, `settings_snapshot`. The summary exposes `model`, `skip_reason`, the nesting and iteration fields, `tool_call_count` and `would_have_called` (SQL `jsonb_path_exists`). The worker records `model` for `agent.llm` Steps (the configured model) and `skip_reason: "branch not taken"` on Steps skipped by a Branch, in the row and in the `step.status` event data. Tool-call records are written by the Agent runtime once ADR-019/020 give Agents Tools; until then the field is empty.

**Playground marker.** `playground` is `trigger_type == "playground"`, read from the record (summary, detail and list). The `playground` trigger type comes from ADR-020's migration `0011`; the API test and the e2e fixture insert real Playground-shaped rows (an Agent, no Workflow).

**Event order.** `PostgresExecutionStore._emit` takes `pg_advisory_xact_lock(hashtextextended('execution_events:<id>', 0))` before inserting, so concurrent writers of one Execution commit in `seq` order (the lock is held until their transaction commits). The UI still tolerates gaps and late lower `seq` values.

**Browser streaming.** The buffering BFF proxy cannot carry SSE and now refuses `executions/*/stream`. `apps/web/app/api/stream/[organizationId]/[executionId]` streams the API's SSE response through, authenticating upstream with the session's **bearer header** (the stream endpoint accepts it), so no stream token exists in the browser. It validates both ids as UUIDs, applies the same-origin check, forwards only a numeric `last_event_id`, refreshes an expired access token once (shared single-flight `lib/server/refresh.ts`), never relays an upstream error body, aborts upstream when the browser goes away and forwards the client address, so the API's stream caps (per user and organization) and rate limits still apply. The Execution routes get an additional strict CSP (`default-src 'none'`, no images, frames, media or workers).

**UI model.** `apps/web/features/executions/model`: `schemas.ts` (defensive parsing, unknown statuses become `UNKNOWN`), `timeline.ts` (a reducer where every Step field is last-writer-wins by `seq`, so duplicates, gaps and any arrival order give the same result; `reconcile` merges the authoritative summary using `last_event_seq`), `live.ts` (the SSE reader: resume from the highest applied `seq`, 1 s to 30 s jittered backoff reset by a frame, 10 failed attempts then paused with Retry, reconciliation after every reconnect and at the end, a terminal Execution never opens a stream), `virtual.ts` (windowing above 200 rows, overscan 20), `payload.ts` (64 KiB UTF-8 cap, escaping of control and bidirectional characters, depth-limited display), `announce.ts` (one polite announcement per 2 s).

**Structure rendering (ADR-024, completing the extension points).** The worker writes `parent_step_id` (the For-Each Step's id; for a Step skipped by a top-level Branch, that Branch's), `iteration_index` and `iteration_total` on body Steps, `branch` on a Branch Step, `join` (`{policy, inputs: [{node_id, status}]}`) on a Join Step, `for_each` (`{count, failed}`) on a For-Each Step, and the skip reasons `branch_not_taken` and `upstream_failed`; `branch`, `join` and `for_each` are also in the completion event's `data`. `StepSummary` exposes `branch`, `join` and `for_each` (read through the same `details` extraction as the other additions). `buildRows` nests by `parent_step_id`, orders siblings by `iteration_index`, and `Timeline.tsx` / `Inspector.tsx` render `took <path>`, `join <policy>: <node> <status>, ...`, `item i of n`, the For-Each counts, and humanised skip reasons (`branch_not_taken` shows as "branch not taken"). Body Step ids are `<for_each>[<i>]/<node>`, so every iteration has its own rows and retry history.

## Memory (ADR-026)

Every memory Tool call is audited like any Tool call (`audit_logs`, `tool.<outcome>`): redacted arguments with the value reduced to `value_size` and `value_sha256`, the Execution, the Step node and the Agent Version; `details.tool_details` carries `size`, `replaced` and `found`. User and Admin deletions through the API are audited as `memory.entry_deleted`, `memory.namespace_deleted` and `memory.settings_updated` without any value. The expiry sweep logs the number removed (`agentflow.worker.memory`).
