# ADR-011: Durable workflow execution

- **Status:** Implemented (pending approval)
- **Phase:** 4 – Execution Engine
- **Priority:** Critical
- **Depends on:** ADR-007, ADR-010
- **Gate:** Previous ADR must be READY with all acceptance tests passing before this one starts.

## Decision

Temporal owns workflow lifecycle, retries, timers and long-running execution; external work happens only in activities.

## Context

Executions must survive restarts, support signals (approvals) and be resumable.

## Alternatives considered

- Celery/queue: rejected, no durable state machine.
- In-process executor: rejected.

## Consequences

- + Durability and replay.
- - Determinism constraints on workflow code.

## Scope (requirements)

- Workflow and activity definitions executing validated versions.
- Status tracking: PENDING, RUNNING, WAITING_APPROVAL, COMPLETED, FAILED, CANCELLED.
- Retries, timeouts, cancellation, signals.
- Persisted execution history; resumption after worker restart.
- Stable workflow IDs; idempotent activities; duplicate delivery safe; version-aware.

## Acceptance tests

- [x] Successful execution; activity retry; activity timeout.
- [x] Worker restart; cancellation; duplicate execution prevention.
- [x] State persistence; long-running resumption (a real worker is SIGKILLed mid-activity, a new one resumes the workflow from Temporal history; multi-hour runs are not soak-tested).

## Security considerations

- No nondeterministic network/DB calls inside workflow code.

## Implementation notes

Full description: [docs/architecture/execution.md](../architecture/execution.md).

- New shared package `packages/execution-contract` (`agentflow_execution`): workflow name, id derivation (`execution-<uuid>`), messages, error types, Temporal client helpers. API and worker depend on it, never on each other. Temporalio pinned to 1.37.0.
- Worker: generic `ExecutionWorkflow` (deterministic) plus activities; pluggable `NodeRegistry` keyed by node type (ADR-012/013 register more). `agent.llm` runs `agentflow_agents` only inside an activity. `action.http` and `approval.human` fail the execution with `UnsupportedNodeType` before anything runs. The version is re-validated (`workflow_validation`) in an activity and refused if invalid.
- Persistence: `ExecutionStore` port with a Postgres adapter in SQLAlchemy Core reflecting the migrated tables lazily (the worker never imports `app`). No Alembic revision was needed.
- API: `POST/GET /organizations/{org}/executions`, `POST .../{id}/cancel`; Editor+ to start/cancel, Viewer can read, cross-organization access is 404. API is only a Temporal client (sync dispatcher on its own event-loop thread).
- Transform/condition expressions use a small ast-whitelist evaluator (the schema did not define a language).
- Container: worker runs the real worker; health check `python -m worker.healthcheck` (Temporal poller present). Worker and API images copy the shared packages they import.

## Test results

Actual runs from the worktree (Postgres :5433, Temporal :7233):

- Full `uv run pytest`: 366 passed.
- Seam 1 `apps/worker/tests/test_workflow_execution.py` (time-skipping env): 12 passed.
- Seam 3 `apps/worker/tests/persistence` (real migrated Postgres): 6 passed.
- Seam 2 `apps/worker/tests/restart` (real worker processes, compose Temporal): 1 passed.
- Seam 4 `apps/api/tests/db/test_execution_api.py`: 12 passed.
- `ruff check`, `ruff format --check`: clean. Both `make typecheck` mypy runs: no issues. `lint-imports`: 8 contracts kept. `pnpm lint/typecheck/test`: pass (13 + 2 tests). madge: no cycles.
- `make test-infra`: 44 passed (Docker files changed; worker and API prod/dev images also built and import-checked).

Process note: the unsupported-node, invalid-version and agent tests were written after the code they cover already existed (the first two were red for a missing load_plan error path and then fixed); the Postgres store was written before its tests, and red was shown by temporarily removing the module.

## Known limitations

- Reconciliation of rows with terminated workflows is periodic (default every 5 minutes, after a 10 minute grace), so a row can stay RUNNING for up to that long after a terminate.
- A dispatch whose outcome cannot be determined (the start timed out and Temporal cannot be asked either) leaves the row PENDING until reconciliation fails it as `WorkflowMissing` or the worker starts it.
- Payloads are capped at 500 000 bytes per node output, per node's upstream outputs and for the final output; larger data must be stored elsewhere and referenced.
- Workflow code changes must follow the versioning rule in docs/architecture/execution.md; the replay tests only cover the recorded histories.
- The API does not validate the version up front: an invalid version yields a 201 and then a FAILED execution.
- Time-skipping tests cannot skip time while an activity is in flight, so timeout tests use real 1-2 s timeouts.
- No signal endpoint in the API and no approval semantics (ADR-014); WAITING_APPROVAL is never set yet. No tools (ADR-012), integrations (ADR-013), scheduling (ADR-015); trigger.schedule runs only as an entry node.
- The OpenAI provider is created per `agent.llm` activity; no cost aggregation per execution yet.
- Unclassified handler exceptions are not retried (only `TransientError`, `OSError` and retryable `NodeExecutionError`).
- Retry backoff is constant (the schema only has `retry_backoff_seconds`), minimum 1 s.
- Execution list endpoint is not implemented.

## Completion record

- Commit hash: see the commit that contains this file (`git log -1 feature/adr-011-execution`)
- Result: READY
