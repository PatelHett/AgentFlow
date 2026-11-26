# Durable workflow execution (ADR-011)

Temporal owns lifecycle, retries, timers and long-running execution. LangGraph/LLM reasoning runs only inside an activity (`agent.llm` handler). Workflow code is deterministic: all DB, network and LLM work is in activities.

## Pieces

| Piece                 | Where                                                 | Role                                                                                                                                                                                                                      |
| --------------------- | ----------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `agentflow_execution` | `packages/execution-contract`                         | Shared by API and worker: workflow name, `workflow_id_for(execution_id)` (`execution-<uuid>`), message models, `ErrorType`, `ExecutionStatus`, client helpers `start_execution` / `cancel_execution` / `signal_execution` |
| `ExecutionWorkflow`   | `worker/workflows/execution.py`                       | Generic interpreter: runs one validated version node by node                                                                                                                                                              |
| `ExecutionActivities` | `worker/activities/execution.py`                      | `begin_execution`, `load_plan`, `execute_node`, `finish_execution`, `close_open_steps`, `record_skipped_steps`                                                                                                            |
| `NodeRegistry`        | `worker/registry.py`                                  | Node type -> async handler. Built in: `trigger.manual`, `trigger.schedule`, `action.transform`, `condition.branch`, `agent.llm`, and (ADR-012, when the worker has a tool runner) `action.tool`                           |
| `ExecutionStore` port | `worker/store.py`                                     | Persistence port; `PostgresExecutionStore` (SQLAlchemy Core, tables reflected from the migrated schema, lazily)                                                                                                           |
| API                   | `app/api/executions.py`, `app/services/executions.py` | `POST /organizations/{org}/executions`, `GET .../{id}`, `POST .../{id}/cancel`; Temporal client only                                                                                                                      |

The worker never imports `app` (import-linter). Decision: the worker writes state itself through its own store port with reflected tables, so the Alembic migrations stay the single source of truth and no ORM is shared. No new migration was needed.

## Flow

1. API (Editor+) inserts a PENDING `workflow_executions` row (`temporal_workflow_id = execution-<id>`), commits, then starts the workflow (id reuse policy `REJECT_DUPLICATE`, conflict policy `FAIL`; a duplicate start is reported as `already_started`, and the `(organization_id, temporal_workflow_id)` unique constraint backs it). If Temporal is unreachable the row becomes FAILED (`DispatchFailed`) and the API answers 503.
2. `begin_execution` sets RUNNING. If the row is already terminal the workflow returns without running.
3. `load_plan` loads the exact version, re-validates it with `workflow_validation` (organization's active connections form the context) and refuses invalid versions (`WorkflowInvalid`) or unsupported node types (`UnsupportedNodeType`, e.g. `action.http`) before anything runs.
4. The workflow walks the plan in topological order. A node runs if it is an entry trigger or has a live incoming edge; `condition.branch` selects the edge whose `source_handle` is `"true"`/`"false"`. Unreached nodes are recorded SKIPPED. Final output = outputs of executed nodes with no executed successor.
5. `execute_node` records the step (`execution_steps`, attempt = Temporal attempt), runs the handler, stores output. A node already COMPLETED is returned from storage, never re-run.
6. `finish_execution` writes COMPLETED / FAILED / CANCELLED (first terminal status wins).

Node data: handlers see `input` (trigger input), `upstream` (output per live predecessor) and the flattened upstream outputs. Transform/condition expressions use a small `ast`-whitelisted evaluator (`worker/expressions.py`): names, key lookup, comparisons, boolean/arithmetic operators, `len/str/int/float/bool/abs/min/max/sum`; no calls to anything else, no attribute access to Python objects.

## Reliability

- Retries: per node `execution.max_attempts` with constant `retry_backoff_seconds` (minimum 1 s). Typed non-retryable errors (expression, unsupported, invalid agent output) are not retried.
- Timeouts: activity `start_to_close` = `execution.timeout_seconds` (default 300 s); whole execution = `timeout_seconds` of the request (API default 24 h) enforced inside the workflow, recording FAILED `ExecutionTimeout`; Temporal's own execution timeout is a backstop 5 min later.
- Cancellation: API `cancel` -> Temporal cancel -> workflow closes open steps CANCELLED and records CANCELLED. A PENDING execution whose workflow never started is cancelled directly in the database. Finished executions give 409.
- Worker restart: workflow state replays from Temporal history; an attempt left RUNNING by a killed worker is closed FAILED (`AttemptAbandoned`) when the next attempt starts, or by `close_open_steps` on failure.
- Signals: generic `deliver_signal(SignalMessage)`, de-duplicated by `signal_id`; names returned in `ExecutionResult.signals_received`; query `execution_state`. Approval semantics (`approval.human`, WAITING_APPROVAL) are in [approvals](approvals.md) (ADR-014).
- State-write activities retry with capped backoff, so a short database outage does not fail executions.

## Operations

`python -m worker` runs the worker (`AGENTFLOW_TEMPORAL_ADDRESS`, `AGENTFLOW_TASK_QUEUE`, `AGENTFLOW_DATABASE_URL`, OpenAI settings for `agent.llm`). The container health check is `python -m worker.healthcheck`: healthy only while Temporal reports a poller on the task queue. Worker and API images now copy the shared packages they import and extend `PYTHONPATH`.

## Tests

- `apps/worker/tests/test_workflow_execution.py`: time-skipping Temporal, in-memory store (success and branching, agent node with the mock provider, retry, timeout, execution timeout, cancellation, duplicate start, signals, unsupported and invalid versions).
- `apps/worker/tests/persistence`: real migrated Postgres through the real workflow; idempotency and organization scoping of the store.
- `apps/worker/tests/restart`: real worker processes against the compose Temporal, SIGKILL mid-activity, restart, completion.
- `apps/api/tests/db/test_execution_api.py`: auth, roles, cross-organization 404, cancel/start edge cases with a fake dispatcher.
