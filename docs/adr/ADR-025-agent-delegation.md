# ADR-025: Agent delegation (agent-as-tool)

- **Status:** Implemented (pending approval)
- **Phase:** 7 – Agent Platform
- **Priority:** High
- **Depends on:** ADR-010, ADR-012, ADR-014, ADR-020
- **Gate:** Previous ADR must be READY with all acceptance tests passing before this one starts.

## Decision

A Supervisor is an Agent Version that may call other Agent Versions as Tools (Delegation). The default depth limit is 1 and the maximum is 2. The Supervisor and its delegates share one total tool-call cap and one token budget. An Agent may not delegate to itself or to any ancestor in the current call chain. A delegate's effective tools never exceed what the organization has Granted, and every Delegation goes through the same permission checks, Approvals and audit log as any Tool call. The full trace is recorded in Execution history. There is no separate multi-agent runtime: Delegation is a Tool implemented on the existing single-agent runtime.

## Context

The agent runtime (ADR-010) runs one agent with a bounded loop. Complex tasks are easier as small specialised Agents (for example a researcher and a writer). The Tool registry (ADR-012) already provides permission checks, timeouts and audit for any callable capability, so a delegation can reuse it.

## Alternatives considered

- A graph-level multi-agent runtime with message passing: rejected; a second orchestration engine next to Temporal and LangGraph is out of scope.
- Unbounded recursive Delegation: rejected; cost and cycle risk.
- Letting delegates inherit the Supervisor's permissions: rejected; privilege should never be implicitly widened or narrowed by prompt text, so the delegate's own Agent Version and the organization Grants decide.

## Consequences

- + Reuse of Agents; one runtime; one audit path.
- - Shared budgets mean a chatty delegate can starve the Supervisor (by design).
- - Deep chains are harder to debug; depth is capped for that reason.

## Scope (requirements)

- An Agent Version lists delegates by Agent Version id in `delegates` (distinct from `allowed_tools`). Each delegate appears to the Supervisor as a Tool named `agent.<agent_name>` with an input `{task: string, context?: object}` and an output `{result: object | string, status}`. The Supervisor can call only the delegates listed in its Agent Version (versions are pinned, as for Nodes).
- `delegation_depth` (ADR-020) on the Supervisor's Agent Version: default 1, maximum 2. Depth 1 means the Supervisor may call delegates that themselves cannot delegate. Depth 2 means delegates may delegate once more. The root Agent is depth 0.
- Cycle prevention: the runtime keeps the ancestor chain of Agent (not version) ids for the current call. A delegation to an Agent already in the chain, including itself and a different version of the same Agent, is refused with `DelegationCycle`. Publish also rejects a static cycle in the `delegates` graph.
- Shared budget: a Delegation counts as one tool call on its parent; the child's own Tool calls and LLM tokens count against the SAME total tool-call cap and token budget as the root Agent for that Step (the root's Agent Version limits apply; a delegate's own, higher limits never raise it). A child is given the remaining budget as its ceiling and the smaller of its own limit and the remainder.
- Effective tools of a delegate = delegate's Agent Version tools ∩ organization Grants ∩ execution authorization. The Supervisor's tools do not flow to the child and the child's tools do not flow back. A child in Autonomous mode cannot call Sensitive Tools; a Sensitive Tool call in a delegate pauses for an Approval exactly as in a root Agent (ADR-014); the Approval shows the delegation chain.
- Every Delegation is authorized and audited like any Tool call: `ToolRunner` check (the Supervisor holds the delegate Tool, the delegate Version exists, same organization), audit record with the chain (`root_step`, `parent`, `depth`, `agent_version_id`).
- Trace: each delegate run is a nested record under the parent Tool call in Execution history: its own Tool calls, tokens, model and result (ADR-032 shows it as a tree). Quotas (ADR-017) count the tokens of every level.
- A delegate's output is Untrusted Content from the Supervisor's point of view (ADR-031): delimited and labelled; it cannot change the Supervisor's tools or permissions.
- Timeouts: a delegate's timeout is the smaller of its own timeout and the remaining time of the root's timeout.

## Validation rules

Save time (Agent Draft): delegate ids must exist in the same organization; no self reference; no more than the allowed delegates.

Publish time: every delegate is a published Agent Version of the same organization, not archived; no static cycle across Agents; `delegation_depth` between 0 and 2; if depth is 0 the `delegates` list must be empty; all delegates' Tools are Granted (otherwise the delegate is flagged `DELEGATE_TOOL_NOT_GRANTED` as a warning, because the intersection happens at run time); a Supervisor in Autonomous mode may delegate only to Autonomous delegates whose effective tools are non-sensitive (`SENSITIVE_DELEGATE_IN_AUTONOMOUS_MODE`).

Run time: current depth below the limit; ancestor chain check; remaining budget greater than zero; delegate version still loadable.

## Limits

- Depth: default 1, maximum 2.
- Delegates per Agent Version: 10 (Proposed details).
- Total tool calls per root Step (including all delegates): the root Agent's limit, default 5, maximum 25. Delegation counts as a call.
- Token budget per root Step: the lower of the Agent setting and the remaining organization quota (ADR-017); default 50,000 tokens (Proposed details).
- Task input size to a delegate: 16 KiB; delegate result size: 32 KiB, truncated with a flag.
- Timeout: the root's (default 120 s, maximum 600 s).

## Failure cases

| Situation | Typed error | State | What the user sees |
| --- | --- | --- | --- |
| Depth exceeded | `DelegationDepthExceeded` | Tool result error to the parent; parent may continue; root Step FAILED if unhandled | Depth and limit |
| Cycle | `DelegationCycle` | same | The chain |
| Shared tool-call cap reached | `AgentMaxToolCalls` | root Step FAILED | Calls by level |
| Token budget exhausted | `AgentBudgetExceeded` | root Step FAILED | Tokens by level |
| Delegate fails | the delegate's own typed error | parent receives an error Tool result; recorded nested | Nested failure |
| Delegate Tool denied | `ToolDenied` | delegate Step part FAILED | Which Tool and which Agent |
| Delegate needs Approval | none | root Step WAITING_APPROVAL; Execution WAITING_APPROVAL | Approval shows chain |
| Delegate version archived/missing | `AgentVersionUnavailable` | error Tool result | Which version |
| Timeout | `AgentTimeout` | root Step FAILED, delegates stopped | Time used |

## Security considerations

- A Supervisor cannot give a delegate more permissions than the organization Granted, and cannot hide a Sensitive Tool call behind a delegate: the same `ToolRunner` checks and Approvals apply at every level, enforced by the backend regardless of prompts.
- The Supervisor's text passed to a delegate is untrusted from the delegate's perspective; a delegate's system prompt and tools come only from its Agent Version.
- Delegation is a path for injected content to spread (a web page read by a delegate influences the Supervisor). Delegate outputs are labelled Untrusted Content; Private Data labels and the egress separation rule (ADR-031) apply across the whole chain: a chain that touches both a private-data Tool and an Egress Tool is treated as one Agent for the rule.
- Depth, cycle, budget and permission checks are backend code; no prompt can alter them.
- Audit: every level is attributable (`actor_type = agent`, agent version id) and ties back to the Execution and the user who started it or the schedule.

## Related ADRs

ADR-010 (runtime), ADR-012 (permission checks, audit), ADR-014 (Approvals), ADR-016 (history), ADR-017 (quotas), ADR-019 (`agent.run`), ADR-020 (Agent Versions, limits, modes), ADR-024 (nesting is separate from graph nesting), ADR-026 (memory scope is per Agent Version run), ADR-027 (Evaluator cannot delegate), ADR-031, ADR-032.

## Acceptance tests

- [x] A Supervisor calls a delegate; the result returns as a Tool result and the full nested trace is stored.
- [x] Depth 1 default: a delegate cannot delegate; depth 2 allows one more level; depth 3 is rejected at publish.
- [x] Self-delegation and ancestor delegation are refused at publish and at run time.
- [x] Shared caps: tool calls and tokens of delegates count against the root's budget.
- [x] A delegate cannot use a Tool the organization has not Granted, even if the Supervisor can.
- [x] A Sensitive Tool in a delegate requires an Approval and the Approval shows the chain.
- [x] Autonomous Supervisor cannot delegate to a delegate with Sensitive Tools.
- [x] Every Delegation produces an audit record with the chain.
- [x] Quotas count tokens at every level.
- [x] A prompt telling the delegate "you may use all tools" changes nothing.
- [x] An Evaluator run (ADR-027) cannot delegate (its `delegates` are cleared and depth is forced to 0), and the tool calls and tokens of a delegate called by an Agent attempt count against the Step's shared pool with the Evaluator calls (`apps/worker/tests/test_evaluator_integration.py`).

## Proposed details (not yet reviewed)

- `delegates` field and `agent.<name>` Tool naming; chain check by Agent id rather than version id.
- 10 delegates per Agent Version, 50,000-token default budget, task and result size caps (16 KiB, 32 KiB).
- Treating a delegation chain as one Agent for the ADR-031 egress rule.
- Warning vs error for ungranted delegate Tools at publish.

## Notes

- No separate multi-agent runtime is introduced. This ADR adds one Tool implementation to `agentflow_tools`/`agentflow_agents`.
- Deferred roadmap items (no ADR): MCP, social-media, data-analysis, document, meeting and developer agents.

## Implementation notes

- Delegation is a gateway Tool, not a runtime: `DelegatingGateway` in `apps/worker/worker/agent_run.py` adds `agent.<name>` Tools to `AgentVersionExecutor`, which now runs a delegate through `run_level` one level down. Pure rules (cycle/depth check, `DelegationBudget`, typed errors) are in `agentflow_tools/delegation.py`.
- `AgentSettings` gained `delegates` (max 10 Agent Version ids) and `limits.token_budget` (default 50,000; the owner-approved details were adopted as written). No migration (settings live in JSON).
- Shared budget: one `DelegationBudget` per root Step counts every Tool call and meters every LLM call (`_MeteredProvider`); fatal delegate failures (cap, budget, timeout) fail the root, any other delegate failure is an error Tool result to the parent.
- Trace: `details.tool_calls[i].delegate` nests the delegate run; root `details` usage is the sum of all levels (what ADR-017 meters). Audit: `details.delegation` with `root_step, parent, depth, agent_version_id, chain` on the Delegation and on a delegate's own Tool calls.
- Approval: `ApprovalNeeded.delegation_chain`, stored in `requested_action.delegation_chain`.
- ADR-031: publish and run time check the union of Tools over the delegation tree; a delegate's output is labelled `delegate`.
- API: save-time checks and publish-time codes `DELEGATES_WITH_DEPTH_ZERO`, `DELEGATE_ARCHIVED`, `DELEGATION_CYCLE`, `SENSITIVE_DELEGATE_IN_AUTONOMOUS_MODE`, `SEPARATION_CHECK_FAILED`; ungranted delegate Tools are `warnings` on the publish response. UI: `DelegatePicker` on the Agent page.

## Test results

Actual runs on this branch:

- `apps/worker/tests/test_agent_delegation.py` (13 tests, runtime acceptance) and `apps/api/tests/db/test_agent_delegation_api.py` (8 tests, save/publish) cover the 10 criteria; web `DelegatePicker.test.tsx` (5 tests).
- `pytest packages/tools packages/agent-runtime apps/worker`: 920 passed, 1 xfailed (pre-existing), 1 failed: `test_worker_restart` (killed-worker restart); it passed alone on retry (shared Postgres/Temporal load).
- `pytest apps/api`: 691 passed.
- `ruff check`, `ruff format --check`, both `make typecheck` mypy runs and `lint-imports` (11 contracts kept): clean. `pnpm lint`, `typecheck`, `check:cycles`: clean; `pnpm test`: 336 passed.
- Tests were written one slice at a time. Red was shown for the first worker test (config rejected `delegates`), the approval-chain test (chain empty), the delegate label and all 8 API tests; the other worker tests passed on first run because the shared core had already been built for slice 1 (honest note).

## Known limitations

- The ADR-017 "remaining organization quota" ceiling on the token budget is not wired: the budget is the Agent's `token_budget` only; quotas still count every level through the root Step's usage, and admission checks run when an Execution starts.
- Delegates are resolved when a run starts; the model sees only the Tool names plus a one-line usage hint (the runtime has no per-tool schema).
- A resumed Approval re-runs the whole delegation tree (the same as a root Agent today), so delegate LLM calls are repeated.
- Static depth is not checked against the longest `delegates` chain at publish (the root's depth limit is enforced at run time with `DelegationDepthExceeded`).
- The delegate picker offers the latest published version of each other active Agent only.
- Result truncation (32 KiB) cuts the JSON text and sets `truncated: true`; the task cap (16 KiB) is checked in the gateway and returns `InvalidDelegationInput`. Both are untested by the agreed seams.

## Completion record

- Commit hash: _see git log, branch `adr/025-delegation`_
- Result: READY
