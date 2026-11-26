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

Events grow with executions (storage growth is the stated trade-off); there is no retention job yet.

## Structured logs in production (ADR-018)

With `AGENTFLOW_ENVIRONMENT=production` (or `AGENTFLOW_LOG_JSON=true`) the API and the worker write one JSON object per line to stdout (`agentflow_execution.json_logging`): `ts`, `level`, `logger`, `service`, `message`, `trace_id` when one is bound, and structured fields.

- **API:** `RequestLogMiddleware` takes the caller's well-formed `X-Trace-Id` or generates one, binds it for the request, echoes it on every response (also errors) and writes one `agentflow.api.access` line (`method`, `path` without the query string, `status`, `duration_ms`). uvicorn's access log is disabled because it prints query strings (stream tokens, OAuth state), and `httpx`/`httpcore` INFO logs are silenced for the same reason. An unhandled exception is logged with its trace id and answered with a generic 500.
- **Worker:** each node activity binds the execution's trace id and logs `node started/completed/failed/waiting for approval` with `execution_id`, `node_id`, `node_type`, `attempt` (and `duration_ms` or `error_type`). Payloads, inputs and outputs are never logged.
- **Join:** the same trace id appears on the API access line, the execution row, the worker's node lines and the LLM correlation ids, so `docker compose logs api worker | grep <trace id>` reconstructs a request.
- **No secrets:** structured fields go through `redact()`, message text and exception traces are masked (bearer tokens, JWTs, URL credentials, `key=value`), and the process registers its own secret values (signing key, DB password, webhook secret, encryption keys) for exact masking. Tests: `test_json_logging.py`, `hardening/test_request_logging.py`, `test_security_attacks.py::test_a_busy_session_never_writes_a_secret_to_the_logs`, `test_worker_logging.py`, and the live stack's log checks.
- Docker rotates the container logs (`json-file`, 10 MB x 3 per container). There is no log shipping or alerting: an operator reads `docker compose logs`.
