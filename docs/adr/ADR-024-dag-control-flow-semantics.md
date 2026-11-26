# ADR-024: DAG control-flow semantics

- **Status:** Proposed (not implemented)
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

- [ ] Cycles, including through a For-Each body, are still rejected.
- [ ] Branch without `else` is rejected (`BRANCH_MISSING_ELSE`); exactly one path runs; unchosen paths are SKIPPED Steps; non-boolean result fails.
- [ ] Existing two-way `condition.branch` Workflow Versions run unchanged.
- [ ] Fan-out runs branches concurrently; Join `all`, `any` and `optional` behave as specified, including a failed and a skipped input.
- [ ] `JOIN_WITHOUT_FANOUT` and `JOIN_TOO_FEW_INPUTS` are rejected.
- [ ] For-Each with 21 items and default `max_items` fails with `ForEachTooManyItems`; 101 `max_items` is rejected at save; concurrency 6 rejected.
- [ ] Results keep input order with concurrency 5 and out-of-order completion.
- [ ] `fail_fast` stops remaining items; `continue` completes with failures reported.
- [ ] Nesting depth 3 rejected (`NESTING_TOO_DEEP`); total body-execution cap enforced.
- [ ] `{{ item.x }}` works in the body and is rejected outside.
- [ ] Deterministic order: two replays of the same history yield identical command sequences (Temporal replayer test).
- [ ] Worker killed mid For-Each resumes without re-running completed iterations.
- [ ] Maximum-size For-Each stays under the history limit (test with a time-skipping environment and an event-count assertion).
- [ ] Cancellation closes every running iteration CANCELLED.

## Proposed details (not yet reviewed)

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

_To be completed after implementation._

## Test results

_To be completed after implementation (actual command output summary, not assumptions)._

## Known limitations

_To be completed after implementation._

## Completion record

- Commit hash: _pending_
- Result: _READY / BLOCKED_
