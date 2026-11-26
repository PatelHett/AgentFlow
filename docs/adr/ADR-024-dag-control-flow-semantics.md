# ADR-024: DAG control-flow semantics

- **Status:** Implemented (pending approval)
- **Phase:** 7 – Agent Platform
- **Priority:** Critical
- **Depends on:** ADR-005, ADR-007, ADR-011, ADR-016, ADR-019
- **Gate:** Previous ADR must be READY with all acceptance tests passing before this one starts. Implemented alongside ADR-032 (timeline and inspector).

## Decision

The Workflow graph stays acyclic (ADR-005 is unchanged: cycles are rejected). Control flow is expressed with three explicit constructs: Branch (exactly one outgoing path is chosen, an else path is mandatory, unchosen paths become SKIPPED Steps), parallel fan-out with a Join Node that has an explicit join policy, and For-Each (a fixed body run once per item, with a hard item cap, bounded concurrency, a nesting limit and an explicit failure policy). Scheduling order is deterministic. Workflow code stays deterministic and all external work happens in activities.

## Context

Today the interpreter (ADR-011) walks a validated plan in topological order; a node runs if it is an entry trigger or has a live incoming edge; `condition.branch` selects the edge whose `source_handle` is `"true"` or `"false"`; unreached nodes are recorded SKIPPED. There is no Join, no way to run a body for each item, no defined behaviour when parallel paths fail, and results are only "outputs of executed nodes with no executed successor". The schema rejects cycles twice: the Pydantic model raises on a cycle and the validator reports `UNSUPPORTED_CYCLE`.

## Alternatives considered

- Allow cycles for loops: rejected; unbounded execution, unbounded Temporal history and cost. Bounded retry of an Agent is an attribute of a Node (ADR-027), not a graph cycle.
- A general while-loop Node: rejected for the same reason; For-Each with a hard cap covers list processing.
- Implicit join (a Node with two incoming edges waits for both): rejected; implicit semantics hide failure and skip behaviour. A Join Node makes the policy visible.
- Nested unbounded For-Each: rejected; the product of caps must be bounded.

## Consequences

- + Every Execution has a statically bounded maximum number of Steps.
- + Failure and skip behaviour is explicit and visible in the timeline (ADR-032).
- - Users must add Join and For-Each Nodes deliberately.
- - For-Each cannot express "repeat until condition".

## Scope (requirements)

### Branch

- `condition.branch` is extended: an ordered list of cases `[{name, expression}]` plus a mandatory `else`. Evaluation is top to bottom; the first true case is chosen; if none, `else`. Exactly one outgoing path is chosen. Edges leave the Branch through `source_handle` equal to a case name or `else`. The existing two-way form maps onto cases `true` and `else` (handle `false`), so existing Workflow Versions still run.
- Every Node reachable only through unchosen paths is recorded as a SKIPPED Step (reason `branch_not_taken`), as today.
- Case expressions use the Expression language (ADR-019); they evaluate to a boolean or fail with `ExpressionError`. A non-boolean result fails the Step with `BranchResultNotBoolean`; there is no truthiness coercion.

### Parallel and Join

- Parallel execution is created by fan-out: a Node with more than one outgoing edge (not a Branch) starts all its successors.
- A Join Node (`control.join`) has two or more incoming edges and a `policy`:
  - `all` (default): waits for every incoming path; runs when all are COMPLETED or SKIPPED, and at least one is COMPLETED.
  - `any`: runs as soon as the first incoming path COMPLETES; remaining paths still finish (they are not cancelled) but the Join does not re-run.
  - `optional`: each incoming edge may be marked `optional`; a failed or skipped optional path does not fail the Join; a required path must COMPLETE.
- Outputs: the Join output is an object keyed by incoming Node id (`{ "<node_id>": <output> }`); skipped or failed optional paths are `null` and flagged in `status` fields (`{"completed": [...], "skipped": [...], "failed": [...]}`).
- Failure propagation: if a path feeding a Join with policy `all` FAILS, sibling paths still running are allowed to finish up to a grace of 30 s (Proposed details) or are cancelled per the Execution `on_failure` setting (`fail_fast`, default: cancel running siblings and fail the Execution; Proposed details), the Join Step is recorded SKIPPED with reason `upstream_failed`, and the Execution ends FAILED with the original error as `failure_reason`. With `any`, a failed path is ignored while another path may still complete; if all paths fail the Join is FAILED.
- A fan-out without a Join may converge only at an `output` Node, which is treated as an implicit `all` Join with warning `IMPLICIT_JOIN` (Proposed details); otherwise the validator requires a Join.

### For-Each

- `control.for_each` config: `items` (a Reference to a list, ADR-019), `max_items` (default 20, maximum 100), `concurrency` (default 1, maximum 5), `on_item_failure`: `fail_fast` (default) or `continue`, and a `body`: a fixed sub-graph (Nodes and edges stored inside the For-Each Node, acyclic, with exactly one entry and one exit port).
- If the list is longer than `max_items` the Step FAILS with `ForEachTooManyItems` before any item runs; the list is never silently truncated.
- Data flow into the body: `item` is the current element, `item_index` the position. References `{{ item.<field> }}` are valid only inside the body (ADR-019); body Nodes may also reference `nodes.<id>` of Nodes outside the For-Each that are upstream of it (read-only).
- Data flow out: the For-Each Step output is `{ "results": [...], "count": n, "failed": k }`; `results` preserves the input order regardless of concurrency. With `continue`, a failed item contributes `{ "error": {type, message} }` at its index. With `fail_fast`, the first failed item cancels items not yet started and running ones where possible, the For-Each Step is FAILED and `results` is not produced.
- Nesting depth limit: 2 (a For-Each body may contain one For-Each, which may not contain another). A total body-execution cap of 200 per Execution applies across all nesting (Proposed details).
- Body Steps are real Steps (ADR-016) with `parent_step_id`, `iteration_index` and `iteration_total` recorded in `details`.
- Sensitive Tool calls in a body require one Approval per call (ADR-014); the Step shows WAITING_APPROVAL per iteration.

### Deterministic scheduling

- The plan's topological order breaks ties by node id (lexicographic), then by edge id. When several Nodes are ready they are started in that order; with concurrency they run concurrently but their start order, recorded events order basis and result order are fixed.
- Within For-Each, items are dispatched in index order; completion order may vary but result order does not.
- Replays (Temporal) produce the same command sequence because ordering depends only on the plan and recorded results, never on wall-clock or random values.

### Temporal mapping

- Workflow code (the interpreter) is deterministic: no I/O, no clock reads other than Temporal's, no randomness; Branch, Join and For-Each scheduling decisions are pure functions of the plan and previous results.
- All external work (Tool calls, LLM calls, database writes, Expression evaluation that reads data) happens in activities, as in ADR-011. Expression evaluation may run in the workflow only if proven pure and deterministic; the default is the existing activity path.
- Parallel paths and concurrent items are `asyncio.gather` over activity calls with a semaphore for `concurrency`.
- History size guard: the body is limited to 20 Nodes; at the maxima, 100 items times 20 body Nodes is 2,000 activity executions, each about 6 events, which is below Temporal's 51,200-event history limit; the 200 body-execution total cap (Proposed details) keeps nested cases bounded as well. The interpreter checks a running estimate and fails with `ExecutionTooLarge` before reaching the limit. Large item data is never placed in workflow history: activities read it from the store by reference (ids), not by value.
- Cancellation (ADR-011) propagates to every running parallel path and iteration; open Steps are closed CANCELLED.

## Validation rules

Save time (new `IssueCode` values; severity error unless noted):

- `UNSUPPORTED_CYCLE` (existing): any cycle, including through For-Each bodies.
- `BRANCH_MISSING_ELSE`: a Branch without an `else` edge. `BRANCH_DUPLICATE_CASE`, `BRANCH_HANDLE_UNKNOWN`.
- `JOIN_WITHOUT_FANOUT`: a Join whose incoming paths do not share a common fan-out ancestor (or a Branch ancestor for `any`). `JOIN_TOO_FEW_INPUTS` (fewer than 2 incoming edges). `JOIN_INVALID_POLICY`.
- `FOR_EACH_UNBOUNDED`: `max_items` missing, over 100, or `items` is not a list-typed Reference. `FOR_EACH_CONCURRENCY_TOO_HIGH` (over 5).
- `NESTING_TOO_DEEP`: For-Each nesting over 2.
- `FOR_EACH_BODY_INVALID`: more than one entry or exit, more than 20 Nodes, a trigger or `output` Node in the body, an edge crossing the body boundary other than through `item` and upstream references.
- `ITEM_OUTSIDE_FOR_EACH` (ADR-019).
- `IMPLICIT_JOIN` (warning), `UNREACHABLE_NODE` (existing).

Run time: the list length is checked when the For-Each starts (`ForEachTooManyItems`); `items` that is not a list fails with `ForEachInvalidItems`; plan re-validation as in ADR-011.

## Limits

- For-Each: items default 20, maximum 100; concurrency default 1, maximum 5; nesting depth 2; body 20 Nodes; total body executions per Execution 200 (Proposed details).
- Branch cases: 10 plus `else`. Join incoming edges: 20. Fan-out width: 10 (Proposed details).
- Parallel running Steps per Execution: 10 (Proposed details). Per-organization concurrency still limited by ADR-017 concurrent Executions.
- Steps per Execution: 1,000 (Proposed details); exceeding fails with `ExecutionTooLarge`.
- Item payload passed to an activity: 256 KiB; larger items fail with `ItemTooLarge`.

## Failure cases

| Situation | Typed error | Step / Execution state | What the user sees |
| --- | --- | --- | --- |
| Branch result not boolean | `BranchResultNotBoolean` | Branch Step FAILED; Execution FAILED | The expression and the type returned |
| Too many items | `ForEachTooManyItems` | For-Each Step FAILED, no item started | Item count and limit |
| Item failure, `fail_fast` | the item's own error | failed item FAILED; later items CANCELLED/SKIPPED; For-Each FAILED; Execution FAILED | Which item (index) failed and why |
| Item failure, `continue` | the item's own error | failed item FAILED; For-Each COMPLETED with `failed: k` | Failed items listed in `results` |
| Parallel path fails (`all`) | original error | Join SKIPPED (`upstream_failed`); Execution FAILED | Failing path highlighted |
| All paths of `any` Join fail | `JoinFailed` | Join FAILED; Execution FAILED | Every path error |
| History size estimate exceeded | `ExecutionTooLarge` | Execution FAILED before the limit | Explanation |
| Cancellation | `ExecutionCancelled` | open Steps CANCELLED | Cancelled steps |
| Worker restart mid-iteration | none | Temporal replays; completed Steps are returned from storage and not re-run (ADR-011) | Nothing |

## Security considerations

- The caps are enforced by the backend (validator and interpreter) and cannot be changed by prompts, Agents or data. A model cannot create a Node, an edge, a loop or an item count.
- A For-Each list may come from untrusted data (Messages, search results, webhook payloads). `max_items` bounds the damage: cost, calls and time are all bounded, and Tool Approvals still apply per call. Items are Untrusted Content inside the body.
- Concurrency multiplies Tool calls per second; per-Tool and per-domain rate limits (ADR-021, ADR-022) and quotas (ADR-017) apply to every iteration.
- Sensitive Tools inside a body each need their own Approval; an Approval for one item never covers another.
- Deterministic workflow code means an attacker cannot induce non-determinism that breaks replay.
- Organization isolation is unchanged; all body Steps carry the same `organization_id`.

## Related ADRs

ADR-005 (DAG), ADR-007 (validator), ADR-011 (interpreter, Temporal), ADR-014 (Approvals in bodies), ADR-016 (Step records, events), ADR-017 (quotas), ADR-019 (References, `item`), ADR-021, ADR-022 (rate limits), ADR-025 and ADR-027 (bounded, non-graph retries), ADR-032 (timeline renders these structures).

## Acceptance tests

- [x] Cycles, including through a For-Each body, are still rejected. _`test_control_flow.py`, `test_control_flow_join_for_each.py` (validator): a cycle inside a body and a top-level cycle give `UNSUPPORTED_CYCLE`._
- [x] Branch without `else` is rejected (`BRANCH_MISSING_ELSE`); exactly one path runs; unchosen paths are SKIPPED Steps; non-boolean result fails. _Worker `test_control_flow_branch_join.py`; non-boolean results fail with `BranchResultNotBoolean`, the Branch Step is FAILED._
- [x] Existing two-way `condition.branch` Workflow Versions run unchanged. _Covered by the existing two-way test and a new one; one deliberate change: a two-way condition that returned a non-boolean used to be coerced by truthiness and now fails (see Known limitations)._
- [x] Fan-out runs branches concurrently; Join `all`, `any` and `optional` behave as specified, including a failed and a skipped input. _Concurrency is asserted by the number of simultaneously running handlers; `all` with a failed path ends FAILED with the Join SKIPPED (`upstream_failed`), `any` ignores one failure and fails with `JoinFailed` only when all fail, `optional` tolerates a failed optional path and fails on a required one._
- [x] `JOIN_WITHOUT_FANOUT` and `JOIN_TOO_FEW_INPUTS` are rejected. _Validator tests._
- [x] For-Each with 21 items and default `max_items` fails with `ForEachTooManyItems`; 101 `max_items` is rejected at save; concurrency 6 rejected. _Validator tests for 101 and 6; the worker test for 21 items asserts no item started._
- [x] Results keep input order with concurrency 5 and out-of-order completion. _Handlers finish in reverse order, `results` stay in index order, five items ran at once._
- [x] `fail_fast` stops remaining items; `continue` completes with failures reported. _`fail_fast` also cancels the iterations still running (their Steps are CANCELLED)._
- [x] Nesting depth 3 rejected (`NESTING_TOO_DEEP`); total body-execution cap enforced. _The 200 cap is `MAX_BODY_EXECUTIONS`, fails with `ExecutionTooLarge` before the items run._
- [x] `{{ item.x }}` works in the body and is rejected outside. _Validator: `item` in a body is accepted and outside is `ITEM_OUTSIDE_FOR_EACH`. Worker: `item` in an Expression in the body; Reference resolution of `item` in tool arguments is ADR-019's tested path._
- [x] Deterministic order: two replays of the same history yield identical command sequences (Temporal replayer test). _`replay/test_replay_control_flow.py`: two runs issue the same activity sequence (siblings start in node-id order whatever the definition order), recorded histories replay twice; three histories (`adr024-*.json`) joined the replay corpus._
- [x] Worker killed mid For-Each resumes without re-running completed iterations. _Real Temporal and Postgres: the worker is SIGKILLed while item 2 runs; items 0, 1 and 3 ran once, item 2 twice._
- [x] Maximum-size For-Each stays under the history limit (test with a time-skipping environment and an event-count assertion). _100 items x 8 body nodes at concurrency 5 completes below 51,200 events; 100 x 11 nodes (1,100 Steps) fails with `ExecutionTooLarge` at the 1,000-Step cap (see Known limitations)._
- [x] Cancellation closes every running iteration CANCELLED. _Three iterations running at cancellation are CANCELLED, the not-yet-started ones have no Step._

## Proposed details (approved by the owner, adopted as written)

- Node type names `control.join`, `control.for_each`; the Branch `cases` plus `else` shape and keeping the two-way form compatible.
- Join output shape, 30 s sibling grace and the `on_failure` setting, `IMPLICIT_JOIN` warning, output-only implicit join.
- Numeric limits not given in the interview: body 20 Nodes, 200 total body executions, 10 fan-out width, 10 parallel Steps, 1,000 Steps per Execution, 256 KiB per item.
- Step detail fields `parent_step_id`, `iteration_index`, `iteration_total`.
- Error names.

## Notes

- ADR-032 (timeline and inspector) is implemented alongside this ADR, because the structures here need a way to be seen.
- Retries with an Evaluator are bounded attempts inside one Node (ADR-027), not graph cycles.
- Deferred roadmap items (no ADR): MCP, social-media, data-analysis, document, meeting and developer agents.

## Implementation notes

- **Schema (`make schema`).** New category `control`; `control.join` (`policy` all/any/optional) and `control.for_each` (`items`, `max_items`, `concurrency`, `on_item_failure`, `body` of `{nodes, edges}` with typed nodes); `condition.branch` config is either `expression` (two-way) or `cases: [{name, expression}]`; `WorkflowEdge.optional` (serialised only when true). The `else` path is an edge with handle `else`, not a config field. New `IssueCode`s: the ADR's plus `JOIN_REQUIRED`, `JOIN_TOO_MANY_INPUTS` and `FANOUT_TOO_WIDE`.
- **Validator (`workflow_validation/control_flow.py`).** `flatten()` builds one flat view (top-level nodes, body nodes, body edges, synthetic edges into the body entry and out of its exit) so the node, tool, separation and Reference rules also cover body nodes; ADR-019's `check_references(for_each_body=...)` receives the body ids. Cycles, structure, nesting and Branch/Join/For-Each rules run per level.
- **Interpreter (`worker/workflows/execution.py`).** A new scheduler behind `workflow.patched("control-flow-v1")`: one task per node created in plan order (the plan breaks ties by node id and keeps edges in id order), each waiting for its predecessors with `workflow.wait_condition`. Path outcomes are completed, skipped or failed; Join policies and failure propagation live in `_settle_join`. A For-Each is run by the workflow itself with two new activities (`start_for_each`, `finish_for_each`); iterations are tasks behind a semaphore of `concurrency`, dispatched in index order. Executions recorded before the patch replay on the untouched `_execute_legacy`.
- **Data and Steps.** A body Step has the key `<for_each>[<i>]/<node>` in `node_id` (no migration), `details.parent_step_id` (the For-Each Step's id), `iteration_index`, `iteration_total`. The For-Each Step stores its list in its `input.items`; body activities read one element by reference (`ItemRef`), so item data is never in history. Step `details`: `branch` (Branch), `join` `{policy, inputs}` (Join), `for_each` `{count, failed}`. Skip reasons are `branch_not_taken` and `upstream_failed`; a Step skipped by a top-level Branch has the Branch as `parent_step_id`.
- **Limits in the interpreter.** 10 running Steps (semaphore), 1,000 Steps, 200 body executions, a running history estimate (6 events per activity, stop at 40,000), 256 KiB per item. `ExecutionRequest.on_failure` (`fail_fast` default, `finish_siblings` waits up to 30 s for running siblings).
- **API and UI.** `StepSummary` gains `branch`, `join`, `for_each`. Editor: palette entries, Branch cases (add, rename, reorder, remove; edges follow renames), Join paths (optional flag), For-Each settings and a body editor (an ordered chain, at most 20 nodes, no triggers or `output`; a general sub-graph is edited as JSON). Timeline: "took <path>", Join policy and path outcomes, "item i of n", For-Each counts, skipped rows under their Branch, humanised skip reasons.
- **Shared files touched (minimal edits).** `agentflow_execution/contract.py` (six `ErrorType` members, `ExecutionRequest.on_failure`); worker `store.py` (`begin_step(details)`, `record_skipped(reasons, structures)`, `step_id`, `load_item`), `postgres_store.py`, `registry.py` (Branch and Join handlers, `NodeContext.item_index`/`join`), `messages.py`, `plan.py` (rewritten ordering, nested body plans), `references.py` (`nodes_read_by`); validation `engine.py`, `rules.py`, `catalog_rules.py`; schema `models.py`, `ports.py`, `validation_report.py` and the generated JSON Schema and TypeScript; API `repositories/scoped.py`, `schemas/executions.py`, `services/executions.py`; tests `execution_support.py` (in-memory store), `test_workflow_execution.py` (one test now uses a Join), `restart/test_worker_restart.py`, `timeline.spec.ts`, `timeline_fixtures.py`.
- **Judgement calls.** (1) The BRANCH_MISSING_ELSE rule applies to the `cases` form only: a two-way Branch without a `false` edge was valid before and must still run. (2) A node that receives the paths of a fan-out without a Join is rejected (`JOIN_REQUIRED`); an `output` node only warns (`IMPLICIT_JOIN`). (3) A failure is tolerated by a Join only when a Join with policy `any` or `optional` lies downstream of the failed node (static check); otherwise `fail_fast` cancels the siblings at once. (4) Join output is `{<node id>: output, ..., "status": {completed, skipped, failed}}`. (5) A For-Each result for an iteration whose exit node was skipped by a Branch is `null`. (6) The Steps cap (1,000) is lower than 100 items x 20 nodes (2,000), so that maximum is refused with `ExecutionTooLarge`; a loop of up to 100 items x 9 nodes fits.

## Test results

Actual runs on branch `adr/024-control-flow` (Postgres on localhost:5433, Temporal on 7233 with unique queues, time-skipping environments for the rest):

- `uv run pytest apps/worker -q`: **300 passed, 1 skipped** (the skip is the opt-in history recorder). It includes the new `test_control_flow_branch_join.py` (11), `test_control_flow_for_each.py` (10), `test_control_flow_limits.py` (3), `replay/test_replay_control_flow.py` (7 run, 1 skipped), the real-worker kill test in `restart/` against Temporal on 7233 and Postgres, and all 19 recorded histories (3 new). One earlier whole-suite run had a load-related timeout in `scheduling/test_scheduled_trace_and_quota.py`; that file passed alone (13 passed).
- `uv run pytest packages -q`: **1,662 passed, 1 xfailed** (the existing agent-runtime xfail). New: `test_control_flow.py` and `test_control_flow_join_for_each.py` (validator, 19), plus the JSON Schema, port-contract and issue-code drift tests, regenerated with `make schema`.
- `uv run pytest apps/api -q` (with a copied `.env`, not committed): **684 passed**; new test for the Step summary fields in `test_execution_timeline_api.py`.
- `ruff check .`, `ruff format --check .`, both `mypy` runs of `make typecheck` and `lint-imports` (11 contracts kept): clean. `pnpm lint`, `pnpm typecheck`, `pnpm check:cycles`: clean. `pnpm test`: **352 passed** (web) and 17 (shared packages); `pnpm build`: succeeds.
- Playwright (own API on :8100, Next on :3100): **16 passed, 1 failed**. New: `control-flow.spec.ts` (the Timeline with a Branch, a Join and a For-Each; the editor building Branch cases, a Join and a For-Each body, saving and reloading). The failure is `agent.spec.ts` ("The model provider is not configured"), which fails identically on a clean worktree of the integration head `12cf93e`.
- The red-then-green order was followed for the worker interpreter, the replay, limits and restart tests, the web model and the Timeline. The validator rules and the API summary fields were implemented in the same step as their tests.

## Known limitations

- **Behaviour changes for stored versions.** `load_plan` re-validates, so a version that converged a fan-out at a plain node (a diamond without a Join) is now refused with `WorkflowInvalid` (`JOIN_REQUIRED`); a two-way condition whose expression was not a boolean used to be coerced and now fails with `BranchResultNotBoolean`. The skip reason is now `branch_not_taken` (older rows read `branch not taken`; the UI shows both).
- `on_failure` is only a field of `ExecutionRequest`: no API or UI sets it, and `finish_siblings` has no automated test. An Approval in a For-Each body is keyed by the body Step (one request per iteration) but is not covered by an automated test.
- The failure-absorption rule is static (a downstream `any`/`optional` Join), not a path analysis; a failure that an `any` Join could absorb never triggers fail-fast, even when another path to the Join is required.
- `item` always means the innermost For-Each element; an inner body cannot read the outer item except through the inner `items` Reference.
- The editor edits a For-Each body as a chain; a general sub-graph needs the JSON editor, body nodes have no canvas positions, and body edges are not drawn.
- The Timeline lists skipped rows under a Branch only for the Branch's direct targets at the top level; nodes skipped further down, and skips inside an iteration, are plain rows. The Join and For-Each details of a Step are live in the stream only once it completes.
- With many parallel iterations cancelled at once, Temporal's time-skipping test server can answer `ACTIVITY_UNKNOWN` and retry the workflow task; the tests that cancel use small concurrency.
- Playwright `agent.spec.ts` fails with "The model provider is not configured" on the unmodified integration head too (checked on a clean worktree of `12cf93e`); it is not caused by this ADR.

## Completion record

- Commit hash: the head of branch `adr/024-control-flow` (see the final report)
- Result: READY
