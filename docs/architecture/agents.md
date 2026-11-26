# Agent configuration and versioning (ADR-020)

An Agent is an organization-owned object with ONE editable Draft and immutable, numbered Agent Versions published from it. `agent.run` Nodes (ADR-019) reference an Agent **Version** by id, never the live Agent, so editing a prompt can never change a saved Workflow or a past Execution.

## Data model (migration `0011`)

| Table / column                                  | Purpose                                                                                                                                                                                                                                                          |
| ----------------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `agent_definitions.config`                      | the Draft (`AgentSettings` JSON). `name` and `description` columns stay authoritative and unique per organization                                                                                                                                                |
| `agent_definitions.revision`                    | Draft counter for optimistic concurrency (starts at 1, +1 on every Draft write)                                                                                                                                                                                  |
| `agent_definitions.status`                      | `active` / `archived`                                                                                                                                                                                                                                            |
| `agent_versions`                                | immutable: `id`, `agent_id`, `organization_id`, `version` (unique per agent), `config`, `published_by_id`, `change_note`, `created_at`. Composite FK `(agent_id, organization_id)`; triggers forbid UPDATE, DELETE, TRUNCATE (`forbid_modification`, as ADR-003) |
| `workflow_executions.workflow_id / _version_id` | now nullable; `agent_id` added. CHECK `playground_shape`: a `playground` row has an agent and no workflow, every other row the reverse                                                                                                                           |
| `workflow_executions.trigger_type`              | gains `playground`                                                                                                                                                                                                                                               |
| `execution_steps.details`                       | holds `agent_version_id`, `agent_id`, `agent_version`, `settings_snapshot` (no schema change)                                                                                                                                                                    |

The migration is reversible and drops no data. Downgrade refuses (with a clear error) when playground executions exist, because execution history is append-only. No backfill: existing `agent_definitions` rows have no versions; their old free-form `config` is shown with defaults and must be fixed and saved before it can be published.

## `AgentSettings` (shared contract)

`packages/tools/src/agentflow_tools/agent_config.py`: name 1-200, description max 2,000, system prompt required max 32 KiB, `provider`, `model`, `temperature` 0.0-2.0, `allowed_tools` (max 20, each must be registered), `limits` and `execution_mode`. Unknown fields are rejected.

| Limit              | Default | Max |
| ------------------ | ------- | --- |
| `max_tool_calls`   | 5       | 25  |
| `max_retries`      | 2       | 5   |
| `timeout_seconds`  | 120     | 600 |
| `delegation_depth` | 1       | 2   |

Limits are validated at save time (API), at publish time (the Draft is re-read) and again at run time (the executor validates the stored version, so a hand-edited row cannot exceed a maximum).

## API (`/organizations/{org}/agents`)

| Route                                        | Role                       | Notes                                                                                                                                |
| -------------------------------------------- | -------------------------- | ------------------------------------------------------------------------------------------------------------------------------------ |
| `POST` (collection), `GET` list, `GET /{id}` | Viewer read, Editor create | `GET` returns the Draft, `revision`, `latest_version`                                                                                |
| `PATCH /{id}/draft`                          | Editor                     | body = full settings; header `If-Match: <revision>` (428 when missing); stale revision is 409 `draft_conflict`, nothing written      |
| `POST /{id}/publish`                         | Editor                     | creates version N+1 or refuses with 422 and a `code` (below); locks the Draft row so concurrent publishes cannot collide on a number |
| `GET /{id}/versions[/{n}]`                   | Viewer                     | newest first, 50 at a time; each version carries a unified diff of the system prompt against the previous one                        |
| `POST /{id}/versions/{n}/restore`            | Editor                     | copies the version into the Draft (revision +1); history is untouched                                                                |
| `POST /{id}/archive`                         | Editor                     | archived Agents cannot be published; existing versions still run                                                                     |
| `DELETE /{id}`                               | Admin/Owner                | 409 `agent_in_use` when a Workflow Version references it (or it has published versions): archive instead                             |
| `POST /{id}/playground`                      | Editor                     | see below                                                                                                                            |

Another organization's Agent is a 404 on every route. Create, publish, restore, archive, delete and playground runs are audit-logged with actor and version.

Publish refusal codes: `TOOL_NOT_GRANTED`, `SENSITIVE_TOOL_IN_AUTONOMOUS_MODE`, `DUPLICATE_TOOL`, `PROVIDER_NOT_CONFIGURED`, `MODEL_MISSING_CAPABILITY`, `SEPARATION_CHECK_FAILED` (each with the offending tool names; never prompt content).

`GET /organizations/{org}/tools` gained `sensitive` (the backend's definition: `requires_approval` or a per-input `approval_predicate`, e.g. `http.request`), which the UI shows as the per-Tool indicator.

## Permissions are never read from a prompt

- **Effective tools** = the Agent's tool list ∩ the organization's Grants (∩ the execution's authorization). It is computed at publish (an ungranted Tool refuses publish) and recorded on the Step; at run time `ToolRunner` re-checks the Grant on **every call**, so a revoked Grant fails the call with `ToolDenied`.
- **Sensitive Tools** always need an approved Approval, in either mode, enforced by `ToolRunner` (the Agent runtime cannot skip it). Approval mode: the `agent.run` step raises `ApprovalNeeded(kind="tool_call")`, the workflow pauses (ADR-014) and the step runs again with the approved request id; the grant is bound to execution, tool and arguments digest and is single use, so a changed call asks again. Autonomous mode: a Sensitive Tool is rejected at publish and, if one is ever present, denied at run time (nobody is asked).
- The system prompt is stored and shown as plain text (React text nodes, `<pre>`), diffed as text, never rendered as HTML (ADR-031). The editor warns on secret-like strings.

## Worker executor (`agent.run`)

`apps/worker/worker/agent_run.py`. `default_registry(provider_factory, tools, agent_versions)` registers `agent.run` when both a tool runner and an `AgentVersionLoader` are given (`PostgresAgentVersionLoader` in production, `InMemoryAgentVersionLoader` in tests). Node config key: `agent_version_id` (and optional `task`, `connection_id`). The handler:

1. loads the version by id and organization (a missing or foreign id fails the step; archived Agents still load),
2. validates the stored settings against `AgentSettings`,
3. resolves the provider/model through `ProviderResolver`,
4. runs the ADR-010 runtime with `max_tool_calls`, `max_retries`, `timeout_seconds`, temperature and model from the version,
5. writes `agent_version_id`, `agent_id`, `agent_version` and `settings_snapshot` (provider, model as resolved, temperature, limits, execution mode, effective tools) plus the usage into the Step `details`, on success **and** on failure.

Typed failures (`details.error_code`): `ToolDenied` (`ErrorType.TOOL_DENIED`), `AgentMaxToolCalls`, `AgentTimeout`, `AgentProviderError`, `AgentInvalidOutput` (message never carries raw model output). Retries apply to malformed output and transient provider errors only, inside the LLM call, never to Tool side effects.

Runtime additions (`packages/agent-runtime`): `AgentConfig.max_tool_calls`, `max_retries`, `temperature`; `AgentMaxToolCallsError`. Defaults keep the previous behaviour for `agent.llm`.

## Imported and cloned Agents (ADR-030, ADR-029)

An Agent created by a Bundle import is a Draft with `imported_unreviewed = true` ("imported, review before running"). Publishing it needs `confirm_prompt_reviewed: true` in the publish request (otherwise 422 `REVIEW_CONFIRMATION_REQUIRED`); the confirmed publish clears the flag, and the Playground refuses a flagged Agent. A Template clone creates Agents (not flagged, `source` = `built-in` or `template:<id>`) with Agent Version 1 written directly; the run-time effective-tools check still applies. See [bundles-and-templates](bundles-and-templates.md).

## Delegation (ADR-025)

A Supervisor is an Agent Version whose `delegates` (Agent Version ids, at most 10, pinned) appear to it as Tools `agent.<agent_name>` with input `{task: string, context?: object}` and output `{status, result}`. There is no second runtime: the delegate runs through the same `AgentVersionExecutor.run_level` one level down.

- **Settings**: `AgentSettings.delegates` (default empty) and `limits.token_budget` (default 50,000, max 1,000,000); `limits.delegation_depth` (0 to 2, default 1) was already there. Pure primitives (`check_delegation`, `DelegationBudget`, typed errors) are in `agentflow_tools.delegation`.
- **Save time** (API): every delegate must be an Agent Version of the same organization, not a version of the Agent itself, and an Agent may be listed once.
- **Publish time** (API, `AgentService._check_delegates_publishable`): depth 0 takes no delegates (`DELEGATES_WITH_DEPTH_ZERO`); delegates must belong to active Agents (`DELEGATE_ARCHIVED`); no static cycle across Agents (`DELEGATION_CYCLE`); an Autonomous Supervisor delegates only to Autonomous Agents without Sensitive Tools (`SENSITIVE_DELEGATE_IN_AUTONOMOUS_MODE`); the ADR-031 separation rule runs over the union of the Tools of the Supervisor and every delegate reachable within the depth (`SEPARATION_CHECK_FAILED`); a delegate Tool that is not Granted is a warning in the response (`warnings: ["DELEGATE_TOOL_NOT_GRANTED: <agent> uses <tool>"]`, never stored).
- **Run time** (worker): the ancestor chain is kept by Agent id (a different version of the same Agent is a cycle: `DelegationCycle`); `DelegationDepthExceeded` when the chain is at the root's `delegation_depth`; both, and `AgentVersionUnavailable` (missing or archived) and `InvalidDelegationInput` (task over 16 KiB, wrong shape), come back to the parent as an error Tool result `{status: "error", error_code, result}` and the parent may continue.
- **Shared budget**: one `DelegationBudget` per root Step. Every Tool call at every level (a Delegation counts as one on its parent) is counted in the gateway; the root's `max_tool_calls` and `token_budget` are the ceiling and a delegate gets the smaller of its own limit and the remainder; every LLM call of every level is metered by `_MeteredProvider`; the timeout is the smaller of the delegate's and the remaining root time. `AgentMaxToolCalls`, `AgentBudgetExceeded` and `AgentTimeout` in a delegate end the root Step (`FAILED`); any other delegate failure (including `ToolDenied`) is an error result to the parent.
- **Permissions**: a delegate's effective Tools are its own Agent Version's Tools intersected with the organization's Grants (re-checked by `ToolRunner` on every call) and its own execution authorization; the Supervisor's Tools do not flow down. A child of an Autonomous Supervisor runs Autonomous (a Sensitive Tool is denied). In Approval mode a Sensitive Tool in a delegate pauses the root Step; the approval request carries `delegation_chain` (names, root first) in `requested_action`, and a resume re-runs the tree with the approved request id.
- **Audit**: every Delegation and every Tool call of a delegate records `details.delegation = {root_step, parent, depth, agent_version_id, chain}` (version ids); `agent_version_id` and `actor = agent` are on the record as for any Tool call.
- **Trace and usage**: each delegate run is stored under the parent's Tool call as `details.tool_calls[i].delegate` (agent version id, depth, status, model, own usage, its own `tool_calls`, result or error); the root Step's `llm_calls`, `prompt_tokens`, `completion_tokens` and cost are the totals of all levels, which is what ADR-017 meters.
- **Untrusted**: the delegate's output reaches the Supervisor in an `<untrusted source="delegate">` block; the Supervisor's task reaches the delegate the same way (`input_source = delegate`).
- **UI**: `DelegatePicker` on the Agent page (ticked latest published versions of other Agents, shown as `agent.<name>`, depth and token budget in the limits grid).

## Evaluator and bounded retries (ADR-027)

`apps/worker/worker/evaluation.py`. An `agent.run` node may carry `evaluator: {agent_version_id, rubric, max_attempts (1..3, default 2, the first run counts), on_exhausted ("fail" | "return_last")}` (schema model `EvaluatorConfig`). `AgentVersionExecutor.run` hands such a request to a bounded `for` loop that calls `run` again for each Agent attempt and each Evaluator call, so Grants, Approvals, `ToolRunner`, audit and ADR-031 blocks are decided exactly as for any Agent run. It is one Step and one `execute_node` Activity: no node, edge or cycle is added.

- **Evaluator run** (`AgentRunRequest.role = "evaluator"`): Autonomous mode forced (a Sensitive Tool is denied, never an Approval), every `memory.*` Tool removed from its tools, `delegates` cleared, delegation depth forced to 0. Its input is the task inputs and the Agent output (cut at 32 KiB with `output_truncated`) as one ADR-031 `delegate` block; the rubric is trusted task text outside the block. It answers `EvaluatorVerdict` (`verdict`, up to 10 `reasons` and `suggested_fixes` of 500 characters; no replacement-content field).
- **Feedback** to attempt n+1 is `evaluator_feedback` (`reasons`, `suggested_fixes`) in the Agent input, with a note that it is advice only.
- **One pool** (`StepBudget`): the Agent Version's tool-call cap, timeout and the optional `limits.max_tokens` are shared by every attempt and Evaluator call; checked before each call (`AgentBudgetExceeded`, `AgentTimeout`; the tool cap ends the run through the runtime's `AgentMaxToolCalls`).
- **Typed errors** (`details.error_code`, `ErrorType.AGENT_FAILED`): `EvaluationFailed` (exhausted, `fail`), `EvaluatorInvalidOutput` (malformed answer after one retry, only if the Evaluator's `max_retries` >= 1), `EvaluatorFailed` (with `details.cause`: `AgentTimeout`, `ToolDenied`, `AgentProviderError`; never `return_last`). Provider failures keep their retryable flag.
- **Output**: the final Agent output plus `evaluation: {verdict, attempts, verified}`; with `return_last`, `verified` is false. Per-attempt outputs are stored unchanged.

**Numbering.** `execution_steps.attempt` still numbers Temporal retries (unique with execution and node). The loop's attempts are `details.evaluation.attempts[]` in the row of the delivery that made them: `{attempt, phase (generation|evaluation), agent_version_id, model, tokens, duration_ms, tool_calls, output | verdict, reasons, suggested_fixes, error_code?, carried?}` plus `outcome` (`passed`, `exhausted_failed`, `exhausted_returned_unverified`, `failed`, `running`). Each attempt is checkpointed as it ends (`AttemptStore.checkpoint_evaluation`, `recorded_evaluation`, no migration); a Temporal retry reads the latest not-completed row and resumes without repeating recorded attempts (they appear as `carried`). The row's top-level usage is only what that delivery spent, so ADR-017 totals never double count; failed rows keep their attempts and usage. The API returns `evaluation` on the step detail (redacted); the Inspector's "Attempts and errors" tab lists each attempt and the unverified flag.

Validation (`workflow_validation/evaluator_rules.py`, facts from `AgentVersionInfo` built by `agentflow_tools.validation.agent_version_info`): `EVALUATOR_NOT_FOUND`, `EVALUATOR_NESTED`, `EVALUATOR_SENSITIVE_TOOL`, `EVALUATOR_SAME_AGENT` (error for the same version, warning for another version of the same Agent), `EVALUATOR_NO_STRUCTURED_OUTPUT`, `EVALUATOR_BUDGET_TIGHT` (warning below 2,000 tokens), `RUBRIC_INVALID` (empty, over 4,096 bytes, or a `{{` Reference); bounds and unknown fields are `INVALID_NODE_CONFIG`. An Evaluator Agent must be published with delegation depth 0 (the default is 1).

## Playground

`POST /agents/{id}/playground {input}` runs the **Draft** inside the API process (interactive, bounded by the Agent's limits). It admits the run against the quotas (ADR-017) and creates a normal `workflow_executions` row with `trigger_type = playground`, `agent_id` and no workflow, plus one step carrying the token usage, so it counts toward the same quotas and appears in Execution history. Read-only Tools run for real through `ToolRunner`. A Sensitive Tool is **never** executed: `PlaygroundGateway` records `would_have_called` (tool and arguments), returns a synthetic `not_executed` result to the model and audits the attempt as denied. No Approval is created and there is no route from a schedule or webhook (the schema forbids a `playground` row with a workflow).

## Integration with sibling ADRs (wave 1)

- **ADR-019**: `agent.run` carries `agent_version_id` and `inputs` (References). `worker.agent_run.AgentVersionExecutor` is ADR-019's `AgentVersionRunner`; the validate endpoint and the worker's plan validation give the validator the organization's Agent Versions (`UNKNOWN_AGENT_VERSION`).
- **ADR-023**: the model is resolved with `LLMProviderResolver` from a `RequestedProvider(provider, model)`; publish refuses with `PROVIDER_NOT_CONFIGURED` or `MODEL_MISSING_CAPABILITY`.
- **ADR-031**: publish calls `check_agent_tool_separation` (`SEPARATION_CHECK_FAILED`); `private_egress_override` (Owner/Admin, permission `agent:separation_override`) lets one Agent hold both kinds of Tool and forces an Approval on every egress call; the executor re-checks at run time.
- **ADR-032**: playground executions have `trigger_type = playground`, `workflow_id = NULL`, `agent_id` set; the Step details carry `agent_version_id`, `settings_snapshot`, `model` and `tool_calls`.

## UI

`apps/web/features/agents` (page `/agents/{organizationId}/{agentId}`, list `/agents`): basic info; system prompt editor with version history (author, time, change note, prompt diff, Restore); model configuration; tool permissions with a sensitivity indicator and a "not granted" marker per Tool; execution limits (with maxima); execution mode; Playground; Save Draft, Publish (with change note), Archive. A 409 shows "Someone else changed this Agent; reload". The BFF proxy forwards `If-Match`. Viewers see everything read-only.
