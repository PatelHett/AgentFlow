# ADR-020: Agent configuration and versioning

- **Status:** Implemented (pending approval)
- **Phase:** 7 – Agent Platform
- **Priority:** Critical
- **Depends on:** ADR-003, ADR-004, ADR-010, ADR-012, ADR-014, ADR-019
- **Gate:** Previous ADR must be READY with all acceptance tests passing before this one starts.

## Decision

An Agent is a reusable, organization-owned object with ONE editable Draft and immutable, numbered Agent Versions published from it. Nodes (`agent.run`, ADR-019) reference Agent Versions, never the live Agent. Workflows have no draft: every Workflow save is an immutable Workflow Version. Every Execution records the exact Workflow Version, the Agent Versions and the resolved model and provider settings it ran with. There are exactly two execution modes, Autonomous and Approval (default). A Sensitive Tool always requires an Approval in either mode; sensitivity is a property of the Tool, enforced by the backend. The system prompt can never grant a permission. The effective tools of an Agent are the Agent's tool list intersected with the organization's Grants, checked at publish and again at run time.

## Context

Today an agent is an inline prompt on an `agent.llm` Node (no Tools, no limits beyond the runtime's `max_iterations` = 5 and `timeout_seconds` = 60) and the `agent_definitions` table (ADR-003: `organization_id`, `name` unique per organization, `description`, `config` JSONB, `created_by_id`) is not used by any Node. Prompts cannot be reused, reviewed, versioned or tested, and a run cannot be reproduced after a prompt is edited.

## Alternatives considered

- Mutable Agents referenced live by Nodes: rejected; editing a prompt would silently change every saved Workflow and break reproducibility and audit.
- A draft for Workflows too: rejected; a Workflow Version is already created on every save (ADR-005), and a second state would double the lifecycle.
- A free-form "permissions" section in the prompt: rejected; prompts are untrusted input to the model, not an authorization mechanism.
- Three or more execution modes (for example "ask for every call"): rejected; two modes keep the safety model explainable.

## Consequences

- + Reproducible Executions and a clean audit trail.
- + Prompt iteration is safe: a Draft changes nothing until published.
- - More objects (Agent, Draft, Agent Version) and a migration of `agent_definitions`.
- - A Workflow must be re-saved to adopt a newer Agent Version (deliberate).

## Scope (requirements)

### Agent configuration

An Agent holds: name, description, system prompt, model provider, model, temperature, allowed Tools, execution limits, execution mode.

| Field | Default | Maximum |
| --- | --- | --- |
| max tool calls | 5 | 25 |
| max retries (malformed output, transient provider errors) | 2 | 5 |
| timeout (whole run) | 120 s | 600 s |
| delegation depth (ADR-025) | 1 | 2 |
| execution mode | Approval | n/a |

These map onto the existing runtime bounds (`max_iterations`, `timeout_seconds`, per-tool timeout from the Tool). The runtime's defaults (5 iterations, 60 s) are replaced by these Agent-level values for `agent.run`.

### Draft and versions

- One Draft per Agent (the editable working copy). Saving the Draft changes nothing that runs.
- Publish creates the next Agent Version (`version = previous + 1`, starting at 1), a frozen copy of the Draft configuration. Versions are never updated or deleted (database triggers like ADR-003 `forbid_modification`).
- Restore: copies an older Agent Version into the Draft (it does not alter history). The Draft can then be published as a new version.
- Version history shows author, time, a short change note, and a diff of the system prompt against the previous version.
- Optimistic concurrency on the Draft: every Draft carries a `revision` counter; a save sends the revision it read (`If-Match`); a mismatch is a 409 and nothing is written.
- Archiving: an Agent referenced by any Workflow Version cannot be deleted; it can be archived. An archived Agent cannot be newly referenced or published, but existing Agent Versions still run. An Agent never referenced may be deleted by an Admin or Owner.

### Reproducibility

Each Execution stores: the Workflow Version id; for every `agent.run` Step the Agent Version id and a snapshot of the resolved settings (provider, model name as resolved, temperature, limits, execution mode, the effective tool list after intersection). The Step record keeps this even if the Agent is later archived.

### Execution modes and sensitivity

- **Autonomous**: the Agent may call non-sensitive Tools only. Any Sensitive Tool in the effective tools is rejected at publish.
- **Approval** (default): non-sensitive Tools run directly; a call to a Sensitive Tool pauses the Step for an Approval (ADR-014).
- A **Sensitive Tool** is any Tool that sends, writes or deletes. Sensitivity is declared on the Tool registration in trusted code (today the `requires_approval` flag, with its per-input predicate and `side_effects`) and is enforced by `ToolRunner` regardless of mode, Agent configuration, prompt or Workflow. A Sensitive Tool call without an approved Approval is refused.
- The system prompt can NEVER grant permissions: no text in a prompt, a Message, a web page or a Tool output changes the effective tools or the sensitivity of a Tool.
- **Effective tools** = Agent tool list ∩ organization Grants (ADR-012) ∩ Tools allowed by the execution's authorization. Computed at publish (a Tool not Granted blocks publish with `TOOL_NOT_GRANTED`) and again on every Tool call at run time (a Grant revoked after publish makes the call fail with `ToolDenied`).

### Agent page (UI)

Sections, in order: basic info (name, description); system prompt editor with version history; model configuration (provider, model, temperature) with capability flags (ADR-023); tool permissions with a sensitivity indicator per Tool; execution limits; execution mode; test Playground; actions Save Draft, Publish, Restore a version.

### Playground

- Runs the Draft against a test input the user types.
- Read-only Tools execute for real, count toward quotas (ADR-017) and appear in Execution history marked `playground` (ADR-032).
- Sensitive Tools are NEVER executed in the Playground. The attempted call is recorded as "would have called <tool> with <arguments>" and the Agent receives a synthetic "not executed" result.
- Playground runs use no Workflow, create no Approvals, and cannot be triggered by schedule or webhook.

### Migration plan for `agent_definitions` (described, not written)

1. Keep the table and its `(organization_id, name)` uniqueness; its `config` JSONB becomes the Draft configuration and gains `revision` and `status` (`active`/`archived`) columns.
2. Add `agent_versions` (immutable): `id`, `agent_id`, `organization_id`, `version`, `config` JSONB, `published_by_id`, `created_at`, `change_note`, composite FK `(agent_id, organization_id)`, unique `(agent_id, version)`, modification-forbidding triggers.
3. Backfill: every existing row gets no versions (none were referenced); `agent.llm` Nodes are untouched.
4. Add a nullable `agent_version_id` and a `settings_snapshot` JSONB to `execution_steps.details` (no schema change if kept in `details`).
5. Reversible Alembic revision following ADR-003 conventions; no data is dropped.

### Roles

Viewer: read Agents, versions, history. Editor and above: create, edit the Draft, publish, restore, use the Playground, archive. Admin and Owner: also delete unreferenced Agents and change organization defaults. (ADR-004 roles.)

## Validation rules

Save (Draft) time: name 1-200 characters, unique per organization; description max 2,000 characters; system prompt required, max 32 KiB; temperature 0.0-2.0; limits within the maxima above; every Tool name must exist in the registry; unknown fields rejected; stale `revision` rejected.

Publish time (stricter): all Draft rules plus every allowed Tool is Granted to the organization, mode Autonomous contains no Sensitive Tool, the model provider and model exist and expose the capabilities needed (tool calling if any Tool is allowed, structured output; ADR-023), and no Tool listed twice. Publish with a validator error is refused and no version is created.

Workflow save time: an `agent.run` Node must reference an existing Agent Version of the same organization (ADR-019).

Run time: effective tools re-computed per call; limits enforced by the runtime (max tool calls, timeout, retries); the Agent Version is re-loaded by id (never by name).

## Limits

- Max tool calls 25 (default 5); max retries 5 (default 2); timeout 600 s (default 120 s); delegation depth 2 (default 1).
- System prompt 32 KiB; description 2,000 characters; name 200 characters.
- Agents per organization: 200; Agent Versions kept per Agent: unlimited, listed 50 at a time (Proposed details).
- Allowed Tools per Agent: 20.
- Playground runs count toward the same quotas as any Execution (ADR-017).

## Failure cases

| Situation | Typed error | State | What the user sees |
| --- | --- | --- | --- |
| Concurrent Draft edit | HTTP 409 `draft_conflict` | nothing written | "Someone else changed this Agent; reload" |
| Publish with ungranted Tool | `TOOL_NOT_GRANTED` | no version | Which Tool; ask an Admin |
| Publish with Sensitive Tool in Autonomous | `SENSITIVE_TOOL_IN_AUTONOMOUS_MODE` | no version | Which Tool; switch mode or remove |
| Grant revoked after publish | `ToolDenied` | Step FAILED | Tool name |
| Tool call limit exceeded | `AgentMaxToolCalls` | Step FAILED | Calls made |
| Agent timeout | `AgentTimeout` (existing `AgentTimeoutError`) | Step FAILED | Seconds elapsed |
| Provider unavailable after retries | `AgentProviderError` | Step FAILED | Generic provider message |
| Invalid output after retries | `AgentInvalidOutput` | Step FAILED | Validation message; raw output is not shown unredacted |
| Delete referenced Agent | HTTP 409 `agent_in_use` | nothing deleted | Offer to archive |
| Playground sensitive call | none (recorded) | Playground run COMPLETED | "Would have called ..." |

## Security considerations

- Prompt text is data. The backend decides permissions from Tool registration, Grants and execution authorization, never from prompt content, model output or Message content.
- A Sensitive Tool cannot run without an approved Approval in any mode. The Approval is checked by `ToolRunner`, not by the Agent runtime, so a compromised or injected model cannot skip it.
- Editor role can edit prompts but cannot Grant Tools; Grants stay Admin/Owner (ADR-012). Publishing never widens permissions.
- System prompts are stored and displayed as plain text, never rendered as HTML (ADR-031). They may contain no secrets; the editor warns on secret-like strings and redaction applies in logs.
- Organization isolation: every query is scoped by `organization_id` with composite FKs; another organization's Agent is a 404.
- All publish, restore, archive and delete actions are audit-logged with actor and version.

## Related ADRs

ADR-003 (`agent_definitions`, immutability triggers), ADR-004 (roles), ADR-005 (Workflow Versions), ADR-008, ADR-023 (providers, capabilities), ADR-010 (runtime), ADR-012 (Grants, sensitivity), ADR-014 (Approvals), ADR-016 (history), ADR-017 (quotas), ADR-019 (`agent.run`), ADR-025 (delegation), ADR-026 (memory tools), ADR-027 (Evaluator), ADR-029 and ADR-030 (copying Agent Versions), ADR-031, ADR-032.

## Acceptance tests

- [x] Draft edits do not affect Agent Versions or running Executions.
- [x] Publish creates version N+1; versions cannot be updated or deleted (trigger test).
- [x] Restore copies an old version into the Draft only.
- [x] Concurrent Draft saves: the second gets 409.
- [ ] An Execution records Workflow Version id, Agent Version ids and resolved settings; they are unchanged after the Agent is edited or archived. _(Not ticked: the Step records and loader immutability are tested, but no full Workflow execution through Temporal exists until ADR-019 adds `agent.run` to the validator.)_
- [x] Autonomous mode rejects Sensitive Tools at publish; Approval mode pauses on a Sensitive Tool call.
- [x] A Sensitive Tool never runs without an approved Approval, in either mode, even when the prompt says it is allowed.
- [x] Tool not Granted blocks publish; Grant revoked after publish blocks the call at run time.
- [x] Playground: read-only Tool runs and counts toward quota and is marked `playground`; Sensitive Tool is not executed and is recorded as "would have called".
- [x] Viewer cannot edit; Editor can edit and publish; cross-organization access is 404.
- [x] Referenced Agent cannot be deleted, only archived; archived Agent Versions still run.
- [x] Limit maxima are enforced at save and at run time.

## Proposed details (not yet reviewed)

- Concrete caps: system prompt 32 KiB, 200 Agents per organization, 20 Tools per Agent, name 200, description 2,000.
- `revision` counter and `If-Match` mechanism for optimistic concurrency; `status` column for archiving.
- Table and column names in the migration plan; storing the settings snapshot in `execution_steps.details`.
- Error names (`TOOL_NOT_GRANTED`, `SENSITIVE_TOOL_IN_AUTONOMOUS_MODE`, `AgentMaxToolCalls`, `draft_conflict`, `agent_in_use`).
- Retries apply to malformed output and transient provider errors only, never to Tool side effects.

## Notes

- The product term Sensitive Tool corresponds to the existing `requires_approval` flag on `ToolSpec` (with per-input `approval_predicate`, as used by `http.request` for non-GET methods) and the `side_effects` field. Reconciling the naming is an implementation detail of this ADR.
- ADR-014 provides the approval mechanism; until it is implemented every sensitive call is refused, which is safe.
- Q: whether Persistent Memory writes count as sensitive is an open question, see ADR-026.
- Deferred roadmap items (no ADR): MCP, social-media, data-analysis, document, meeting and developer agents.

## Implementation notes

Full description in `docs/architecture/agents.md`.

- Migration `0011`: `agent_versions` (immutable triggers), `revision` and `status` on `agent_definitions`, nullable workflow ids plus `agent_id` and the `playground` trigger type with a shape CHECK on `workflow_executions`.
- Shared contract `agentflow_tools.agent_config` (`AgentSettings`, limits, `effective_tools`, `ProviderResolver`, `SeparationCheck`); `ToolSpec.sensitive` and `sensitive` in the tool catalogue.
- API `/organizations/{org}/agents` (Draft save is `PATCH` with `If-Match`); Playground runs in the API process.
- Worker `agent.run` executor (`worker/agent_run.py`) records `agent_version_id` and `settings_snapshot` on the Step, also on failure.
- Runtime: `max_tool_calls`, `max_retries`, `temperature`, `AgentMaxToolCallsError`.
- UI: `apps/web/features/agents`. The BFF forwards `If-Match`.
- Judgement call: an Agent with published versions cannot be deleted (versions are immutable); it returns `agent_in_use`, archive instead.

## Test results

Actual runs on this branch (no final full-repo run exists; the shared Postgres was overloaded, so the lead runs the full suite after merging):

- New API tests (agent API, playground, schema, legacy rows, tool catalogue): 39 passed. Earlier full `apps/api`: 593 passed, before the last UI-related changes. Final `uv run pytest apps/api` on the finished branch: 601 passed.
- Worker `agent.run` (9) and persistence (2): passed. `packages/agent-runtime`: 53 passed, 1 pre-existing xfail.
- Web: vitest 214 passed; lint, typecheck and check:cycles pass; `next build` passes; Playwright 6/6 passed.
- ruff check and format, both mypy runs and lint-imports: clean. `make schema`: no drift.

## Known limitations

- **Wave 1 integration (resolved at merge).** The `agent.run` executor is now `worker.agent_run.AgentVersionExecutor`, ADR-019's `AgentVersionRunner`; ADR-019's `make_agent_run_handler` resolves the node's References and hands the Agent Version id, the resolved `inputs`, the trigger input and the upstream outputs to it. The Agent receives `{input, upstream, inputs}`. A missing or malformed Agent Version id fails with ADR-019's `AGENT_VERSION_UNAVAILABLE` (it used to be `AGENT_FAILED`). The placeholder hooks are gone: provider resolution is ADR-023's `LLMProviderResolver` (`RequestedProvider` from the Agent Version's `provider` and `model`; publish needs `JSON_OUTPUT` and, when tools are held, `TOOL_CALLING`), and publish calls ADR-031's `check_agent_tool_separation`. Publish refusal codes are now `PROVIDER_NOT_CONFIGURED` (`LLMConfigurationError`) and `MODEL_MISSING_CAPABILITY` (`LLMCapabilityError`) instead of `MODEL_UNAVAILABLE` and `MODEL_CAPABILITY_MISSING`.
- **Separation override.** `AgentSettings.private_egress_override` (default false) is the Owner/Admin override of ADR-031. Setting it needs the new permission `agent:separation_override` (admins and owners); an editor who sets it, or restores a version that has it, gets 403. With it, the executor builds the gateway with `force_egress_approval=True`, so every egress Tool call needs an approved Approval (the Playground records such a call as `would_have_called`). The Agent form does not show the flag (it keeps the stored value when saving); it can only be set through the API. The executor checks the rule again at run time and refuses an Agent Version that mixes both kinds of Tool without the override.
- **Step details.** The executor writes `agent_version_id`, `settings_snapshot`, `model` and `tool_calls` (`name`, `arguments`, `error`; the audit record has no result, so none is stored) into the Step details, also on a failed Step. `ToolIdentity.agent_version_id` is set, so ADR-021's audit names the exact Agent Version.
- The validator cannot see which Tools an Agent Version holds (it only knows the version id), so the separation rule for `agent.run` nodes is enforced at publish and at run time, not by `PRIVATE_DATA_REACHES_EGRESS` (which covers `action.tool`, `action.http` and `agent.llm` nodes). The API never emits `AGENT_VERSION_NOT_VISIBLE`: an id of another organization is reported as `UNKNOWN_AGENT_VERSION`, so the existence of another tenant's version is not confirmed.

- The `agent.run` executor tests drive the handler directly: the workflow validator rejects the node type until ADR-019 adds it, so no Temporal end-to-end run exists yet.
- Playground Tools that need a connection (mail, calendar) are unsupported: the API has no connection resolver.
- The approval pause re-runs the Agent step from the start after approval.
- Integration points: ADR-019 (node config key `agent_version_id`, validator must check the version exists in the same organization); ADR-023 (replace `get_provider_resolver` and the worker `FactoryProviderResolver`); ADR-031 (replace `get_separation_check`, currently permissive).

## Completion record

- Commit hash: see the branch `adr/020-agents` tip
- Result: READY for review, with the limitations above
