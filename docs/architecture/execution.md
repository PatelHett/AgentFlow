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

1. API (Editor+) inserts a PENDING `workflow_executions` row (`temporal_workflow_id = execution-<id>`), commits, then starts the workflow (id reuse policy `REJECT_DUPLICATE`, conflict policy `FAIL`; a duplicate start is reported as `already_started`, and the `(organization_id, temporal_workflow_id)` unique constraint backs it). If the start call fails or times out the API first asks Temporal (describe by the stable workflow id): the workflow exists -> the row stays PENDING and the call succeeds (the worker moves it on); it does not exist -> the row becomes FAILED (`DispatchFailed`) and the API answers 503; Temporal cannot be asked -> the row stays PENDING, the API answers 503 and reconciliation settles it later. A running workflow is never left behind a FAILED row.
2. `begin_execution` sets RUNNING. If the row is already terminal the workflow returns without running.
3. `load_plan` loads the exact version, re-validates it with `workflow_validation` (organization's active connections form the context) and refuses invalid versions (`WorkflowInvalid`) or unsupported node types (`UnsupportedNodeType`, e.g. `action.http`) before anything runs.
4. The workflow walks the plan in topological order. A node runs if it is an entry trigger or has a live incoming edge; `condition.branch` selects the edge whose `source_handle` is `"true"`/`"false"`. Unreached nodes are recorded SKIPPED. Final output = outputs of executed nodes with no executed successor.
5. `execute_node` records the step (`execution_steps`, attempt = Temporal attempt), runs the handler, stores output. An `agent.run` Step with an Evaluator (ADR-027) loops inside this one Activity and checkpoints each attempt in `details.evaluation`; see [agents](agents.md). A node already COMPLETED is returned from storage, never re-run.
6. `finish_execution` writes COMPLETED / FAILED / CANCELLED (first terminal status wins).

Payload limits: a node output, the upstream outputs handed to one node and the final execution output are each capped at `MAX_PAYLOAD_BYTES` (500 000 bytes of JSON, below Temporal's 512 KiB warning and 2 MiB failure limits). Over the cap the node fails cleanly with the non-retryable `PayloadTooLarge` error: Step FAILED, Execution FAILED with that reason, instead of a workflow task that fails forever and hangs the run.

Webhook starts (ADR-028): `ExecutionService.launch` takes the trigger type from its caller; a delivery to `POST /hooks/{public_id}` records `trigger_type = webhook`, `webhook_id`, no creator and a system audit actor, and the request body is the trigger input. The `trigger.webhook` handler outputs `{"payload": <body>, "content_trust": "untrusted"}` (Untrusted Content, ADR-031); downstream nodes read it as `payload`. See [webhooks](webhooks.md).

Node data: handlers see `input` (trigger input), `upstream` (output per live predecessor) and the flattened upstream outputs. Transform/condition expressions use a small `ast`-whitelisted evaluator (`worker/expressions.py`): names, key lookup, comparisons, boolean/arithmetic operators, `len/str/int/float/bool/abs/min/max/sum`; no calls to anything else, no attribute access to Python objects. It is also resource-bounded: no `**`, sequence repetition and concatenation are checked before allocating and every intermediate or final string/list is capped at 1 000 000 characters/items, the parsed tree may nest at most 40 levels, and every failure (syntax, nesting, memory, recursion, evaluation) is the typed `ExpressionError`, which fails the node without retries.

## Reliability

- Retries: per node `execution.max_attempts` with constant `retry_backoff_seconds` (minimum 1 s). Typed non-retryable errors (expression, unsupported, invalid agent output, payload too large) are not retried. An unclassified exception from a handler is a bug and is not retried either: only `NodeExecutionError(retryable=True)`, `worker.errors.TransientError` and builtin `OSError` (connection and timeout errors) are retried.
- Timeouts: activity `start_to_close` = `execution.timeout_seconds` (default 300 s); whole execution = `timeout_seconds` of the request (API default 24 h) enforced inside the workflow, recording FAILED `ExecutionTimeout`; Temporal's own execution timeout is a backstop 5 min later.
- Cancellation: API `cancel` -> Temporal cancel -> workflow closes open steps CANCELLED and records CANCELLED. This includes a cancel that arrives before or during `begin_execution`: the run still ends in a CANCELLED row (guarded by patch `cancel-during-begin-v1`). A PENDING execution whose workflow never started is cancelled directly in the database. Finished executions give 409.
- Reconciliation: when Temporal ends a workflow without running workflow code (terminate, the execution-timeout backstop, retention loss) the row would stay open. `worker.reconcile.reconcile_open_executions` (also the `reconcile_executions` activity, a periodic task in `python -m worker` every `AGENTFLOW_RECONCILE_INTERVAL_SECONDS`, 300 s, and `ExecutionService.reconcile_open_executions` for one organization) describes the workflow of every open row older than a grace period (`AGENTFLOW_RECONCILE_GRACE_SECONDS`, 600 s) and moves it: terminated -> FAILED `ExecutionTerminated`, timed out -> FAILED `ExecutionTimeout`, cancelled -> CANCELLED, closed without a result -> FAILED `WorkflowClosed`, no such workflow -> FAILED `WorkflowMissing`; open steps are closed with the same reason and the error carries `reconciled: true`. Running workflows are never touched; the mapping is `agentflow_execution.reconciled_terminal`.
- Worker restart: workflow state replays from Temporal history; an attempt left RUNNING by a killed worker is closed FAILED (`AttemptAbandoned`) when the next attempt starts, or by `close_open_steps` on failure.
- Signals: generic `deliver_signal(SignalMessage)`, de-duplicated by `signal_id`; names returned in `ExecutionResult.signals_received`; query `execution_state`. Approval semantics (`approval.human`, WAITING_APPROVAL) are in [approvals](approvals.md) (ADR-014).
- State-write activities retry with capped backoff, so a short database outage does not fail executions.

## Workflow versioning

Workflows replay from history on every redeploy, so the command sequence of `ExecutionWorkflow` (and `ScheduledRunWorkflow`) must stay deterministic for executions already in flight. The rule:

1. A change that alters which commands the workflow issues, their order or their arguments for a given history (new or reordered activities, timers, signals handling that changes control flow, different error paths) must be wrapped in `workflow.patched("<id>")` (`if workflow.patched(ID): new else: old`). Ids are named `<what>-v<n>`, live as `PATCH_*` constants in the workflow module and are never reused.
2. Keep the old branch until no execution recorded without the marker can still be open (longest execution timeout plus Temporal retention), then replace the guard with `workflow.deprecate_patch(ID)` in one release and delete it in the next.
3. Changes that do not alter commands need no guard: activity implementations, handler logic, new optional fields with defaults on activity inputs/outputs, new activities that old histories never reach. Do not rename activities, the workflow type, signals or queries.
4. Every such change adds a recorded history to `apps/worker/tests/replay/histories` (see the script in the test module docstring) and keeps the old files. `apps/worker/tests/replay/test_replay.py` replays all of them with Temporal's `Replayer` and fails on non-determinism.

Current state: `cancel-during-begin-v1` (BEGIN moved under the cancellation handler) and `payload-limits-v1` (fail before scheduling a node whose upstream, or the final output, is over the cap). The ADR-014 approvals and ADR-016 trace changes needed no guard: for any history without an approval request the command sequence is identical, which the replay of histories recorded with the ADR-011 and ADR-014 code proves. `ScheduledRunWorkflow` has not changed since it was introduced.

## Operations

`python -m worker` runs the worker (`AGENTFLOW_TEMPORAL_ADDRESS`, `AGENTFLOW_TASK_QUEUE`, `AGENTFLOW_DATABASE_URL`, OpenAI settings for `agent.llm`). The container health check is `python -m worker.healthcheck`: healthy only while Temporal reports a poller on the task queue. Worker and API images now copy the shared packages they import and extend `PYTHONPATH`.

## Tests

- `apps/worker/tests/test_workflow_execution.py`: time-skipping Temporal, in-memory store (success and branching, agent node with the mock provider, retry, timeout, execution timeout, cancellation, duplicate start, signals, unsupported and invalid versions).
- `apps/worker/tests/persistence`: real migrated Postgres through the real workflow; idempotency and organization scoping of the store.
- `apps/worker/tests/test_expressions.py` (whitelist escapes, resource exhaustion), `test_reconcile.py` and `persistence` (a really terminated workflow is reconciled), `replay/` (determinism).
- `apps/api/tests/db/test_execution_dispatch_timeout.py`: dispatch timeout after a successful start, and API-side reconciliation.
- `apps/worker/tests/restart`: real worker processes against the compose Temporal, SIGKILL mid-activity, restart, completion.
- `apps/api/tests/db/test_execution_api.py`: auth, roles, cross-organization 404, cancel/start edge cases with a fake dispatcher.

## Node catalog, References and the `output` node (ADR-019)

- **References** (`worker/references.py`): `{{ nodes.<id>.output.<port>[.<field>|[n]...] }}`, `{{ payload.<field> }}`, `{{ item.<field> }}` are resolved by the backend in `action.tool.arguments` and `agent.run.inputs` as pure path lookups using the validator's grammar. A whole-value Reference keeps its type; one inside a longer string is interpolated (objects as JSON). A missing key, an index out of range or a `null` fails the step with `ReferenceUnresolved` (not retried; the message names the Reference and the missing segment, never a value). A value that does not match a declared port type fails with `ReferenceTypeError`; a resolved argument over 256 KiB with `ReferenceValueTooLarge`. These are `ErrorType` members in `agentflow_execution`.
- **Which outputs a node sees**: `build_plan` records, per `PlanNode`, `reads` (the node ids named by References or `nodes.<id>` in its expressions) and `port_types`; the workflow passes exactly those outputs to the activity as `NodeRunInput.referenced`. Any upstream node can be read, not only the live predecessors.
- **Expressions** gain `nodes.<id>.output.<port>`, `payload` (the trigger output) and, in a For-Each body, `item`. `input`, `upstream` and the flattened upstream outputs stay. The new names win over a flattened output key of the same name. The whitelist did not change.
- **`output` node**: its handler returns the merged live upstream outputs; when it executed, that is the Execution result exactly. Without one (or when it was skipped), the ADR-011 rule applies unchanged.
- **`agent.run`** is a seam: `worker.registry.make_agent_run_handler(runner)` resolves the inputs and hands `AgentRunRequest` (Agent Version id, resolved inputs, evaluator) to an `AgentVersionRunner` that ADR-020 implements. It maps `AgentVersionUnavailableError` to `AgentVersionUnavailable`. `default_registry` does **not** register `agent.run`; until ADR-020 wires it, a workflow with that node fails `load_plan` with `UnsupportedNodeType`.
