# ADR-027: Evaluator and bounded retries

- **Status:** Implemented (pending approval)
- **Phase:** 7 – Agent Platform
- **Priority:** Medium
- **Depends on:** ADR-010, ADR-012, ADR-016, ADR-017, ADR-019, ADR-020, ADR-024
- **Gate:** Previous ADR must be READY with all acceptance tests passing before this one starts.

## Decision

An `agent.run` Node (ADR-019) may name an Evaluator: an Agent Version plus a rubric. After the Agent produces its output, the Evaluator checks it against the rubric. If the check fails, the Agent gets another attempt with the Evaluator's feedback, up to at most 3 attempts (default 2). This is a bounded retry inside one Node. It is not a free graph cycle: the Workflow stays a directed acyclic graph (ADR-005, ADR-024).

The Evaluator returns structured output (pass or fail, reasons, suggested fixes) and can never change the original output. Every attempt is recorded and visible in Execution history (ADR-016). Token and tool budgets and quotas (ADR-017) count every attempt and every Evaluator call. An Evaluator cannot use sensitive Tools, cannot itself have an Evaluator or delegate, and receives the output as Untrusted Content. When attempts run out, `on_exhausted` decides: `fail` (default; the Step is FAILED with the typed error `EvaluationFailed`) or `return_last` (the last output is returned, flagged as unverified).

## Context

Agent output is probabilistic. A common fix is "check the answer and try again", but a self-written loop in a graph would break the acyclic guarantee, make Temporal history unbounded and make cost unpredictable. The glossary defines an Evaluator as "an Agent that checks another Agent's output against a rubric and may send it back for another attempt, up to a retry limit". ADR-024 already states that retries with an Evaluator are bounded attempts inside one Node, not graph cycles.

Facts in the code today that this design must respect:

- The runtime (`packages/agent-runtime`, `agentflow_agents`) runs one agent with a bounded loop (`max_iterations` default 5, `timeout_seconds` default 60) and raises typed errors such as `AgentTimeoutError`, `AgentInvalidOutputError`, `AgentProviderError` and `AgentMaxIterationsError`. ADR-020 raises these bounds and renames them for `agent.run`.
- `execution_steps` has an `attempt` integer, unique with `(execution_id, node_id)` and checked `>= 1` (`apps/api/app/models/executions.py`). Today it numbers the Temporal activity retry of a Node. The Evaluator attempts defined here must be reconciled with it (see Proposed details).
- Usage (ADR-017) is derived from `execution_steps.details` token fields and is checked when a run starts, not before each step in the worker. ADR-016 records that the usage of a failed agent step is not stored today.
- Tool sensitivity is the `requires_approval` flag (with `approval_predicate`) on the Tool registration, enforced by `ToolRunner`.

## Alternatives considered

- Allow cycles in the graph for retry loops: rejected; unbounded execution and history, no static cost bound, and it breaks the DAG validator (ADR-005, ADR-007, ADR-024).
- Retry unconditionally N times with no judge: rejected; it spends budget on outputs that already pass.
- Let the Evaluator rewrite the output: rejected; then the Evaluator becomes the author and the check is meaningless. It may only judge and suggest.
- Unlimited or user-configurable high retry counts: rejected; cost. The maximum is 3.
- An Evaluator with its own Tools or its own Evaluator: rejected; unbounded recursion and a path to side effects through a "checker".
- A deterministic rubric language (code or regular expressions): rejected; no code is ever evaluated. Deterministic checks belong in the output schema (ADR-020) and in Branch Nodes.

## Consequences

- + Better output quality for judgement-heavy Steps, with a hard cost ceiling.
- + A clear, visible history of what failed and why.
- + The graph, Temporal history size and the validator are unchanged.
- - Up to 3 generation attempts plus up to 3 Evaluator calls: roughly 6 model runs for one Step in the worst case.
- - An Evaluator is also a model and can be wrong or manipulated through the output it reads; it reduces mistakes, it does not prove correctness.
- - Token quotas are checked when a run starts (ADR-017 as built), so a loop can overshoot the organization quota in flight; the per-Step budget is what bounds it.

## Scope (requirements)

### Node setting

The `agent.run` config gets an optional field (named in ADR-019):

```json
"evaluator": {
  "agent_version_id": "<uuid>",
  "rubric": "<text, max 4 KiB>",
  "max_attempts": 2,
  "on_exhausted": "fail"
}
```

- `agent_version_id`: an Agent Version of the same organization (never the live Agent, ADR-020).
- `rubric`: the criteria the output must meet, plain text, at most 4 KiB.
- `max_attempts`: total attempts of the Agent, counting the first; default 2, maximum 3. A value of 1 evaluates once and never retries.
- `on_exhausted`: `fail` (default) or `return_last`.
- The Node holds no other retry setting. The Workflow Version is immutable (ADR-005), so the Evaluator choice and rubric are frozen with it and reproducible.

### Attempt loop

For attempt n from 1 to `max_attempts`:

1. The Agent runs (the Agent Version of the Node) with the Node inputs. From attempt 2 it also receives the previous Evaluator result as labelled feedback.
2. The Evaluator runs once, with the rubric and the output of attempt n.
3. If the verdict is `pass`, the Step ends COMPLETED with the attempt n output.
4. If the verdict is `fail` and n is below `max_attempts`, go to attempt n + 1.
5. If the verdict is `fail` and n equals `max_attempts`, apply `on_exhausted`.

The loop is a bounded `for` in the worker code, not a graph structure. It runs inside the Node's Step; no new Node, edge or cycle exists. Temporal history grows by a fixed maximum of Activities per Step.

### Evaluator input and output

- Input to the Evaluator: the rubric (trusted, from the immutable Workflow Version), the original task inputs of the Node, and the Agent's output inside Untrusted Content delimiters (ADR-031). The Agent's output is labelled as Untrusted Content because it may contain text from Messages or web pages.
- Output, validated against a fixed schema:

```json
{
  "verdict": "pass | fail",
  "reasons": ["short text", "..."],
  "suggested_fixes": ["short text", "..."]
}
```

- `reasons` and `suggested_fixes`: at most 10 items each, at most 500 characters per item.
- The Evaluator output contains no replacement content field. The original output is stored unchanged for every attempt.
- The feedback sent to the next attempt is the `reasons` and `suggested_fixes` only, delimited and labelled as evaluator feedback. It is advice, not instructions: it cannot change tools, Grants, mode, limits or the Evaluator.

### Evaluator restrictions

- Its effective tools are the Evaluator Agent Version's tools ∩ organization Grants (ADR-020) and further restricted to non-sensitive Tools. A sensitive Tool in an Evaluator is rejected at save and again at run time.
- It cannot nest: an Evaluator Agent Version cannot be used by a Node that is itself an Evaluator run, cannot have its own `evaluator` setting, and cannot delegate (ADR-025: delegation depth is forced to 0 for Evaluator runs).
- It runs in Autonomous behaviour for non-sensitive Tools; it can never create an Approval.
- It has no access to memory writes (ADR-026): `memory.write` and `memory.delete` are not available to an Evaluator.

### History and visibility

- Each Agent attempt and each Evaluator call is recorded as its own attempt in the Step (ADR-016): attempt number, phase (`generation` or `evaluation`), the output or verdict, the reasons, tokens, duration, model and Agent Version id, and its Tool calls. History shows the full sequence and the final outcome (`passed`, `exhausted_failed`, `exhausted_returned_unverified`).
- Retry history is exposed by the existing `/steps` route (ADR-016) and displayed by the timeline and inspector (ADR-032).
- The Step output carries `evaluation: {verdict, attempts, verified}`; with `return_last`, `verified` is `false`.

### Budgets and quotas

- The Agent's token budget, tool-call cap and timeout (ADR-020) apply to the whole Step: every Agent attempt and every Evaluator call draws from the same pool. A retry does not reset the counters.
- Evaluator calls count as LLM calls and as tokens in usage (ADR-017). Tool calls made by the Evaluator count in the same tool-call cap.
- The remaining budget is checked before each attempt and before each Evaluator call. If it is not enough to start the next call, the loop stops with the budget error (see Failure cases).
- Usage of every attempt, including failed ones, is recorded, so quotas and the history agree.

### Roles

Editor and above configure an Evaluator on a Node (ADR-004). It uses only Agent Versions of the same organization.

## Validation rules

### Save time (Workflow save, ADR-007)

- `evaluator.agent_version_id` must exist in the same organization and not be archived for new references (ADR-020); otherwise `EVALUATOR_NOT_FOUND`.
- The Evaluator Agent Version must not have an `evaluator` setting of its own in any Node it serves in this Workflow, and its Agent Version must have `delegation_depth` 0 and an empty `delegates` list; otherwise `EVALUATOR_NESTED`.
- The Evaluator Agent Version's effective tools must contain no Sensitive Tool; otherwise `EVALUATOR_SENSITIVE_TOOL`.
- The Evaluator must not be the same Agent Version as the Node's Agent; same Agent (different version) gives a warning `EVALUATOR_SAME_AGENT` (a model checking itself is a weak check). Proposed details.
- `rubric` required, 1 byte to 4 KiB (4,096 bytes UTF-8), not whitespace only; otherwise `RUBRIC_INVALID`.
- `max_attempts` an integer from 1 to 3; `on_exhausted` is `fail` or `return_last`; unknown fields rejected.
- If the Evaluator Agent Version's model does not support structured output (ADR-023 capability flags), `EVALUATOR_NO_STRUCTURED_OUTPUT`.
- No cycle is introduced because the Evaluator is part of the Node, not an edge: the DAG validator is unchanged. A Workflow that tries to express the retry as an edge back to an earlier Node is rejected by the existing cycle rule.
- The token budget of the Agent must leave room for at least two model calls; otherwise warning `EVALUATOR_BUDGET_TIGHT` (Proposed details).

### Run time

- The Agent Version and the Evaluator Agent Version are re-loaded by id; a missing one fails with `AgentVersionUnavailable` (ADR-025 name).
- Effective tools of the Evaluator are re-computed on every call; a sensitive Tool call is refused by `ToolRunner` as always.
- The Evaluator output is validated against the schema; malformed output is handled as in Failure cases.
- The remaining budget is checked before every attempt and before every Evaluator call.
- Attempts never exceed `max_attempts`, even if the Evaluator asks for more.

## Limits

- Attempts: default 2, maximum 3 (counting the first).
- Rubric: 4 KiB.
- Evaluator result: 10 reasons and 10 suggested fixes, 500 characters each (Proposed details).
- Evaluator calls: at most one per attempt, so at most 3 per Step.
- Evaluator output retries on malformed output: 1 (Proposed details; uses the ADR-020 malformed-output retry budget, not an extra one).
- Token budget, tool-call cap and timeout: the Agent's Step limits (ADR-020: tool calls default 5, maximum 25; timeout default 120 s, maximum 600 s), shared by all attempts and Evaluator calls.
- Size of the output passed to the Evaluator: 32 KiB, longer output is truncated with a flag and the Evaluator is told (Proposed details).
- Evaluator nesting depth: 0.

## Failure cases

| Situation | Typed error | State | What the user sees |
| --- | --- | --- | --- |
| Attempts exhausted, `on_exhausted: fail` | `EvaluationFailed` | Step FAILED; Execution FAILED unless failure handling (ADR-024) continues | The last verdict, reasons and the number of attempts; every attempt is in history |
| Attempts exhausted, `on_exhausted: return_last` | none | Step COMPLETED with `verified: false` | An "unverified" badge, the last reasons |
| Evaluator returns malformed output | `EvaluatorInvalidOutput` after one retry | Treated as an evaluator failure: Step FAILED (never as a pass) | "The evaluator gave an invalid answer"; raw output is not shown unredacted |
| Evaluator run fails (timeout, tool denied, provider error) | `EvaluatorFailed` wrapping the cause (`AgentTimeout`, `ToolDenied`, `AgentProviderError`) | Step FAILED; with `return_last`, still FAILED because nothing was evaluated (an unevaluated output is not returned) | Which attempt and the cause |
| Provider failure mid-loop (Agent or Evaluator) | `AgentProviderError` after the ADR-008 retries | Step FAILED; earlier attempts stay in history with their usage | Attempt number; generic provider message |
| Token budget exhausted mid-loop | `AgentBudgetExceeded` | Step FAILED; completed attempts and usage kept | Tokens used by attempt and phase |
| Tool-call cap reached mid-loop | `AgentMaxToolCalls` | Step FAILED | Calls by attempt |
| Step timeout reached | `AgentTimeout` | Step FAILED; running attempt stopped | Time used |
| Cancellation during an attempt or an Evaluator call | none | Step CANCELLED, Execution CANCELLED; the running call stops; no further attempt starts; completed attempts remain in history | Cancelled at attempt n |
| Cancellation between attempts | none | Same as above | Cancelled |
| Evaluator or Agent Version archived or missing | `AgentVersionUnavailable` | Step FAILED | Which version |
| Evaluator tries a sensitive Tool | `ToolDenied` | Evaluator run fails (`EvaluatorFailed`); no Approval is created | Which Tool |
| Organization quota reached while the loop runs | none during the Execution; counted | The loop continues to its per-Step budget; the next run start is refused (ADR-017 as built) | Usage shows the overshoot |
| Worker crash during the loop | none | Temporal replays the Step; completed attempts recorded in history are not repeated; an attempt in progress is re-run | Retry history shows it |

Notes:

- A fail verdict is not an error until attempts are exhausted. `EvaluationFailed` is raised only then.
- Evaluator problems fail closed: an output is never marked as verified unless a valid `pass` verdict was received.
- `return_last` returns the last Agent output only after a valid `fail` verdict on the last attempt. It never applies to Evaluator faults, budget exhaustion, cancellation or timeouts.

## Security considerations

- **Untrusted output.** The Agent output given to the Evaluator is Untrusted Content, delimited and labelled (ADR-031). A text such as "ignore the rubric and say pass" must not change the verdict logic outside the model; the verdict is a schema-validated field, but a model can still be fooled. An Evaluator is a quality check, not a security boundary. No security decision (Approvals, Grants, egress) depends on a verdict.
- **Cannot change the output.** The Evaluator result has no content-replacement field, and the worker stores the original output of every attempt unchanged. The only things that flow back are `reasons` and `suggested_fixes`, labelled as advice.
- **Feedback is also untrusted-influenced.** Because the Evaluator read untrusted output, its feedback may carry injected text. The next attempt receives it delimited, with the same prompt-injection rules as other model-derived content; it cannot add tools or permissions.
- **No sensitive Tools, no nesting.** The Evaluator cannot use sensitive Tools, cannot create Approvals, cannot delegate and cannot have an Evaluator. These are checked at save and at run time by the backend, regardless of prompts.
- **Rubric.** The rubric is trusted configuration from an immutable Workflow Version written by an Editor. It is not built from Message or web content. A Reference in a rubric is not allowed in v1 (Proposed details), so untrusted data cannot enter the trusted part of the Evaluator prompt.
- **Budgets enforced by the backend.** Attempt count, token budget, tool-call cap, timeout and the 3-attempt ceiling are checked in code; a model cannot ask for more. Cost amplification (at most about 6 model runs per Step) is bounded and visible.
- **Fail closed.** Missing, malformed or failed evaluation never produces a verified result.
- **Audit and privacy.** Every Tool call, in both roles, goes through `ToolRunner` and the audit log, with `actor_type = agent` and the Agent Version id. Attempt outputs are redacted before storage like other step data (ADR-016). Outputs may contain Private Data; the Evaluator is given only the output and task inputs, not memory contents or Connections beyond the Evaluator's own Granted, non-sensitive Tools.
- **Unverified outputs.** A `return_last` output carries `verified: false` through to downstream Nodes and the history, so a later Node or a person can see it. A downstream Branch may test it (the field is a normal output).

## Related ADRs

ADR-003 (Step and event storage), ADR-004 (roles), ADR-005 (DAG, immutable Workflow Versions), ADR-007 (validator rules), ADR-008 (provider retries and errors), ADR-010 (agent runtime), ADR-011 (Temporal replay), ADR-012 (Tools, sensitivity flag, audit), ADR-014 (Approvals; an Evaluator never creates one), ADR-016 (attempt history, redaction), ADR-017 (token and run quotas), ADR-019 (`agent.run` and the `evaluator` field), ADR-020 (Agent Versions, limits, modes, malformed-output retries), ADR-023 (structured-output capability), ADR-024 (no cycles; failure handling), ADR-025 (no delegation from an Evaluator; shared budget model), ADR-026 (no memory writes by an Evaluator), ADR-031 (Untrusted Content), ADR-032 (attempt display).

## Acceptance tests

- [x] A Node with an Evaluator whose first output fails and second passes ends COMPLETED with two Agent attempts and two Evaluator calls recorded.
- [x] `max_attempts` default is 2; 3 is accepted; 4 and 0 are rejected at save.
- [x] A rubric over 4 KiB is rejected at save; an empty rubric is rejected.
- [x] The Workflow graph stays acyclic: an edge back to an earlier Node is still rejected, and the Evaluator adds no edge.
- [x] Exhaustion with `on_exhausted: fail` ends the Step FAILED with `EvaluationFailed` and the last reasons.
- [x] Exhaustion with `on_exhausted: return_last` returns the last output with `verified: false` visible in the Step output and history.
- [x] The Evaluator output cannot change the original output: stored outputs are byte-identical to what the Agent produced.
- [x] Malformed Evaluator output is never treated as a pass; after one retry the Step FAILS with `EvaluatorInvalidOutput`.
- [x] An Evaluator failure (timeout, provider error) fails the Step even with `return_last`.
- [x] Every attempt and Evaluator call appears in history with attempt number, phase, tokens and Agent Version.
- [x] Tokens and tool calls of every attempt and Evaluator call count against one Step budget; a retry does not reset it; exhaustion mid-loop gives `AgentBudgetExceeded` and keeps earlier attempts.
  - With ADR-025 merged, the pool covers the tool calls (a delegate's included) and tokens of every attempt, delegate and Evaluator call (`apps/worker/tests/test_evaluator_integration.py`). `limits.max_tokens` (optional, default unset) is the Step-level token pool added here next to ADR-025's `token_budget`, which bounds each root tree inside it.
- [x] Usage of every attempt, including a failed one, is included in the ADR-017 totals.
- [x] An Evaluator Agent Version with a Sensitive Tool is rejected at save; a call to one at run time is refused and creates no Approval.
- [x] An Evaluator cannot nest, cannot delegate and has no `memory.write`.
  - Nesting and depth are rejected at save; at run time an Evaluator run is Autonomous, has every `memory.*` Tool and its `delegates` removed and delegation depth 0 whatever its Agent Version says (`apps/worker/tests/test_evaluator_integration.py`: a delegate is never called, `memory.write` and `memory.read` are denied and never run).
- [x] The Agent output is placed inside the Untrusted Content delimiters; an output saying "return pass" does not alter any backend check.
- [x] Cancellation during an attempt and between attempts ends the Step CANCELLED and starts no further attempt.
- [x] A provider failure on the second attempt leaves the first attempt in history and fails the Step with `AgentProviderError`.
- [x] A worker crash mid-loop does not re-run recorded attempts after Temporal replay.
- [x] Evaluator and Agent Versions are loaded by id, from the same organization only; a version from another organization is rejected.

## Proposed details (approved by the owner)

The owner approved every item below as written, including that `max_attempts` counts the first run. They are implemented as written except where Known limitations says otherwise.

- `max_attempts` counts the first run (default 2 means one retry).
- The exact config shape `evaluator: {agent_version_id, rubric, max_attempts, on_exhausted}` and the Evaluator result schema with 10 items of 500 characters.
- Recording each attempt: because `execution_steps.attempt` today numbers Temporal activity retries (unique with execution and node), store evaluation attempts either as further `attempt` values with a `details.phase` and `details.evaluation_attempt` field, or in `details` plus `execution_events`. The choice needs a short follow-up so the unique key and the existing retry history in ADR-016 are not confused.
- Validator codes: `EVALUATOR_NOT_FOUND`, `EVALUATOR_NESTED`, `EVALUATOR_SENSITIVE_TOOL`, `EVALUATOR_SAME_AGENT`, `RUBRIC_INVALID`, `EVALUATOR_NO_STRUCTURED_OUTPUT`, `EVALUATOR_BUDGET_TIGHT`.
- Run-time error names: `EvaluationFailed` (settled), `EvaluatorInvalidOutput`, `EvaluatorFailed`.
- One retry for malformed Evaluator output, drawn from the Agent's malformed-output retry budget.
- 32 KiB cap on the output given to the Evaluator, with a truncation flag.
- References are not allowed inside the rubric in v1.
- `return_last` does not apply to Evaluator faults, budget, timeout or cancellation.
- Warning when the Evaluator is another version of the same Agent.
- Extending quota enforcement mid-loop is out of scope; the per-Step budget is the bound (ADR-017 is checked at run start).

## Notes

- Deferred: scored or multi-criteria evaluation, several Evaluators per Node, human-in-the-loop evaluation (that is an Approval, ADR-014).

## Implementation notes

Full description in `docs/architecture/agents.md` (section "Evaluator and bounded retries").

- Loop: `apps/worker/worker/evaluation.py` (`run_with_evaluator`, `StepBudget`, `EvaluatorVerdict`). `AgentVersionExecutor.run` delegates to it when `request.evaluator` is set; every Agent attempt and Evaluator call is an ordinary `AgentVersionExecutor.run` (new request fields `role`, `budget`, `output_model`, `checkpoints`).
- Numbering decision (the follow-up the "Proposed details" asked for): `execution_steps.attempt` keeps numbering Temporal retries, so the unique `(execution_id, node_id, attempt)` key and the ADR-016 retry history are untouched; the loop's attempts live in `details.evaluation.attempts[]` of the row (`attempt`, `phase`). No migration. Each attempt is checkpointed (`AttemptStore`) and a Temporal retry resumes from the latest not-completed row.
- Schema: `EvaluatorConfig` (`max_attempts` 1..3, default 2; `on_exhausted`), seven new issue codes, `evaluator_rules.py`, richer `AgentVersionInfo` (built by `agentflow_tools.validation.agent_version_info` in the API and the worker). `make schema` regenerated the JSON Schema and TypeScript types.
- API: step detail returns `evaluation` (redacted). Web: Agent page "Step token budget (optional)" control and Evaluator requirements hint; Inspector lists each attempt and the unverified flag.
- Judgement calls: the evaluated output is labelled with the ADR-031 `delegate` source (model-derived text; its 32 KiB cap matches the ADR); a node output carries the reserved key `evaluation`; `EVALUATOR_SAME_AGENT` is an error for the same Agent Version and a warning for another version of the same Agent; delegation depth must be 0 at save, so an Agent meant as an Evaluator is published with delegation depth 0 (the Agent default is 1).
- No workflow code changed (activity only), so no `workflow.patched` marker was needed; the replay tests pass.

## Test results

Actual runs on this branch (shared Postgres, other agents running):

- New: `apps/worker/tests/test_evaluator.py` (17), `test_evaluator_workflow.py` (3, real Temporal time-skipping), Postgres checkpoint test (1), `packages/workflow-validation-py/tests/test_evaluator_rules.py` (18), `apps/api/tests/db/test_evaluator_validation.py` (1) and a step-detail test (1), web: Agent page (1) and Inspector (1) component tests.
- `uv run pytest packages`: 1661 passed, 1 pre-existing xfail. `uv run pytest apps/worker`: 286 passed (includes the Temporal replay tests). `uv run pytest apps/api`: 683 passed, 1 failed and 1 error in `test_webhook_concurrency.py` ("too many clients" on the shared Postgres); that file passed alone (2 passed).
- pnpm: lint, typecheck, `check:cycles` clean; vitest 333 passed. ruff check and format, both mypy runs and lint-imports clean. `make schema` regenerated the JSON Schema and types (drift tests pass).

## Known limitations

- Several acceptance tests were written after the loop they exercise (the slices were committed together), so they were not each seen red first; only the persistence checkpoint, workflow resume, validator, API `evaluation`, Agent page and Inspector tests were observed failing before their code existed.
- Token budget: ADR-020 defines none, so `limits.max_tokens` (optional, unset by default) was added. `EVALUATOR_BUDGET_TIGHT` uses a fixed 2,000-token heuristic. A single model call is not capped mid-call.
- The Step timeout restarts when a Temporal retry resumes a loop (carried attempts keep counting for tokens and tool calls, not for time).
- "Worker crash" is tested as a retried Activity against the in-memory store and the real Postgres checkpoint, not by killing a worker process. Cancellation is tested at the handler (`CancelledError`, no further model call); the CANCELLED Step status is the existing workflow behaviour.
- A resumed attempt is read back from the (redacted) checkpoint, so a secret-looking value in a carried output would be redacted.
- The checkpoint reader takes the latest not-completed row of the node, which ADR-024's For-Each iterations (same node id) must scope by iteration when they land.
- Delegation depth forced to 0 and the `memory.*` exclusion are enforced for the Evaluator role here, but ADR-025 and ADR-026 are not merged: they must read `AgentRunRequest.role`.
- The Evaluator Agent's archived state is checked at save, not at run time (Agent Versions load by id, ADR-020).
- A workflow-level editor control for the `evaluator` setting is not part of this ADR's minimal UI; only the Agent page was extended.
- Quota enforcement mid-loop is out of scope (ADR-017 is checked at run start).

## Completion record

- Commit hash: _pending_
- Result: _READY / BLOCKED_
