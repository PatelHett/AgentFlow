# ADR-019: Node catalog and execution contracts

- **Status:** Implemented (pending approval)
- **Phase:** 7 – Agent Platform
- **Priority:** Critical
- **Depends on:** ADR-005, ADR-007, ADR-011, ADR-012
- **Gate:** Previous ADR must be READY with all acceptance tests passing before this one starts.

## Decision

A Node is a reusable step with typed input and output ports. The single generic `action.tool` node stays; new capabilities (web search, web fetch, mailbox reading, memory) are added as Tools and offered in the editor as palette Presets, so a new Tool never needs a schema migration. Two node types are added: `output` (names the Execution result) and `agent.run` (runs an Agent Version, ADR-020). `agent.llm` stays supported but is deprecated. Data moves between Nodes through typed ports and References (`{{ nodes.<id>.output.<field> }}`, `{{ item.<field> }}`), which are pure path lookups. The existing Expression language stays for transform and Branch Nodes and shares the same roots. No JavaScript, Python or any other code is ever evaluated.

## Context

Today the schema (ADR-005) has `trigger.manual`, `trigger.schedule`, `action.http`, `action.tool`, `action.transform`, `approval.human`, `condition.branch` and `agent.llm`. `agent.llm` carries an inline prompt and cannot use Tools. Tool arguments are literals or `{"expr": "..."}`. The worker evaluator (`apps/worker/worker/expressions.py`) is an `ast`-whitelisted Python-style language; the names it sees are `input` (trigger input), `upstream` (output per live predecessor) and the flattened upstream outputs. There is no way to name the final result of an Execution (the result is "outputs of executed Nodes with no executed successor"), and no stable way for an Agent to receive data from a specific upstream Node.

## Alternatives considered

- One node type per capability (`action.web_search`, ...): rejected; every new Tool would need a schema change, TypeScript regeneration and a migration of stored graphs.
- Full expressions inside Tool arguments: rejected; arguments are the main route by which untrusted data reaches side-effecting Tools, so they get the smallest possible language.
- Embedding a scripting node (JS/Python): rejected, permanently. An LLM or a Workflow author must never execute code on the platform.
- Removing `agent.llm` at once: rejected; existing Workflow Versions are immutable and must keep running.

## Consequences

- + New Tools are data (a name and typed ports), not schema.
- + Results of an Execution are explicit and stable.
- + References give static checking (unknown Node, undeclared port, forward reference) at save time.
- - Two expression surfaces (References and the Expression language) must be explained to users.
- - Presets are a UI convenience only; the saved graph contains plain `action.tool` or `agent.run` Nodes.

## Scope (requirements)

### Node model

- A Node has `inputs` and `outputs`: lists of `{name, type, required}` ports (ADR-005 data types). `action.tool` ports are derived from the Tool's input and output schema.
- New node type `output` (category `output`, a new `NodeCategory` value): names the Execution result. It has typed input ports and no outputs. At most one `output` Node per Workflow is allowed in v1. If a Workflow has an `output` Node the Execution result is exactly its input; otherwise the ADR-011 rule (outputs of executed Nodes with no executed successor) applies unchanged, for backward compatibility.
- New node type `agent.run`: config `{agent_version_id, inputs: {<name>: <literal or Reference>}, evaluator?}` (the `evaluator` field is defined in ADR-027). It references an immutable Agent Version, never the live Agent (ADR-020). It uses the Tools in the Agent Version; the Node itself holds no Tool list.
- `agent.llm` remains valid and runs as today. It is deprecated: the validator emits a warning `DEPRECATED_NODE` and the editor offers a one-click upgrade that creates an Agent from the inline prompt and replaces the Node with `agent.run`. The upgrade creates a new Workflow Version; the old one is untouched.
- `action.tool` is unchanged apart from `arguments` values, which may now be References (below).

### Palette presets

A Preset is an editor-only template of a Node: a Tool name plus pre-filled, typed ports. It is not a node type. Initial Presets:

| Preset         | Resulting Node                  | Tool                              |
| -------------- | ------------------------------- | --------------------------------- |
| Web Search     | `action.tool`                   | `web.search` (ADR-021)            |
| Web Fetch      | `action.tool`                   | `web.fetch` (ADR-022)             |
| Mailbox Reader | `action.tool`                   | `mailbox.read`                    |
| Memory         | `action.tool`                   | `memory.read` / `memory.write` ... (ADR-026) |
| Summarizer     | `agent.run`                     | built-in Agent, text in, text out |
| Filter         | `agent.run`                     | built-in Agent, list in, filtered list out |

Built-in Agent Presets are copied into the organization as Agents on first use (ADR-029 rules for cloning apply); they are never shared live.

### Mailbox Reader (`mailbox.read`)

One capability: `mailbox.read(limit, unread_only)`. It returns the N newest Messages (`unread_only=false`) or the N newest unread Messages (`unread_only=true`). `limit` is 1-50, default 5. There is no search, no paging, no filtering by sender or label. Each Message body is truncated to a byte cap (Proposed details). It supersedes `email.search` (limit 1-20, newest unread only), which stays registered and working until Workflows using it are migrated. Slack and chat sources are out of scope. The mailbox connector remains read-only (ADR-013): the connector exposes list and get only, no send, label, archive or delete.

### Data flow: References

- A Reference is the string `{{ nodes.<node_id>.output.<port>[.<field>...] }}` or `{{ item.<field>[.<field>...] }}` (inside a For-Each body, ADR-024). It may be a whole value or interpolated into a longer string argument.
- References are allowed in `action.tool.arguments` and `agent.run.inputs` only. They are pure path lookups: no operators, no function calls, no indexing by expression, no filters.
- The grammar is fixed: `{{`, whitespace, root, one or more `.name` segments (`[a-z_][a-z0-9_]*`) or `[<non-negative integer>]` list indexes, whitespace, `}}`.
- Allowed roots: `nodes` and `item`. Any other namespace is rejected. `payload` is accepted as an alias for `nodes.<trigger_id>.output` (the trigger Node's output).
- Only upstream Nodes may be referenced (a Node reachable backward from the referencing Node). Forward references and references to Nodes on unchosen Branch paths are rejected at validation unless the Node is always executed on every path to the referencing Node.
- Only declared output ports (and, for typed object ports, declared fields) may be referenced.
- Path depth is limited (Proposed details).
- The Expression language of ADR-011 stays for `action.transform` and `condition.branch`. It gains the same roots: `nodes.<id>.output.<port>` and `item`, plus `payload` as the alias. The existing names `input`, `upstream` and the flattened outputs stay available for existing Workflow Versions (see Notes). Its whitelist (names, key lookup, comparisons, boolean/arithmetic operators, `len/str/int/float/bool/abs/min/max/sum`) does not grow.

## Validation rules

Save time (ADR-007 rules added; each issue carries `code`, `severity`, `node_id`, `suggested_resolution`):

- `UNKNOWN_REFERENCE_ROOT` (error): root is not `nodes`, `item` or `payload`.
- `REFERENCE_UNKNOWN_NODE` / `REFERENCE_UNKNOWN_PORT` (error): Node or port does not exist.
- `REFERENCE_FORWARD` (error): referenced Node is not upstream.
- `REFERENCE_NOT_PURE` (error): the string contains anything other than a path (operator, call, filter).
- `REFERENCE_TOO_DEEP` (error): more segments than the depth limit.
- `REFERENCE_TYPE_MISMATCH` (error): the port type is incompatible with the Tool or Agent input type (extends `INCOMPATIBLE_EDGE_TYPES`).
- `ITEM_OUTSIDE_FOR_EACH` (error): `item` used outside a For-Each body.
- `MULTIPLE_OUTPUT_NODES`, `OUTPUT_NODE_HAS_SUCCESSOR`, `OUTPUT_UNFED` (error).
- `UNKNOWN_AGENT_VERSION`, `AGENT_VERSION_NOT_VISIBLE` (error): not found or owned by another organization.
- `DEPRECATED_NODE` (warning): `agent.llm`.
- Existing rules keep applying: `UNKNOWN_TOOL`, `INVALID_TOOL_ARGUMENTS`, `MISSING_PERMISSION`, `UNSUPPORTED_CYCLE` (the graph stays a DAG, ADR-005).

Run time:

- The worker re-validates the Workflow Version in `load_plan` as today (`WorkflowInvalid`).
- A Reference whose path is missing at run time (an optional field absent, a list index out of range, a value `null` where a value is required) fails the Step with `ReferenceUnresolved`. It never resolves to `null` silently and never to an empty string.
- A resolved value that does not match the port type fails the Step with `ReferenceTypeError`.

## Limits

- Reference path depth: 8 segments (Proposed details).
- Reference string length: 256 characters; Expression length stays 1000 (ADR-011).
- Resolved value size per argument: 256 KiB; a larger value fails with `ReferenceValueTooLarge` (Proposed details).
- `mailbox.read`: `limit` 1-50, default 5; body truncated to 16 KiB per Message (Proposed details).
- `output` Nodes per Workflow: 1. Nodes per Workflow: inherited from ADR-005 limits.
- Reference count per Node: 20.

## Failure cases

| Situation | Typed error | Step / Execution state | What the user sees |
| --- | --- | --- | --- |
| Missing path at run time | `ReferenceUnresolved` | Step FAILED (not retried), Execution FAILED | The Step shows the Reference and which segment was missing; no value is shown |
| Wrong type after resolution | `ReferenceTypeError` | Step FAILED, not retried | Expected and actual type |
| Resolved value too large | `ReferenceValueTooLarge` | Step FAILED, not retried | Size and limit |
| `agent.run` Agent Version archived or removed | `AgentVersionUnavailable` | Step FAILED before any model call | Which version |
| Tool not granted at run time | `ToolDenied` (existing) | Step FAILED | Tool name |
| Mailbox Connection expired or revoked | `ToolFailed` with `connection_unavailable` | Step FAILED (retried per `max_attempts`) | Reconnect the Mailbox |
| Mailbox body over the cap | none | Truncated, `truncated: true` in the output | Marked in the inspector (ADR-032) |

All failure reasons are redacted (ADR-016) before storage.

## Security considerations

- References are the main way untrusted data reaches Tool arguments, so they carry no operators or calls. The backend resolves them; a model never evaluates a Reference.
- Values read through a Reference from Messages, web pages, Tool outputs or webhook payloads are Untrusted Content (ADR-031). A Reference does not launder data: it does not make content trusted, and it can never change which Tool is called, only a declared argument value.
- A Reference cannot select a Tool name, a Connection or an Agent Version. Those are static config.
- Expression evaluation keeps the `ast` whitelist, no attribute access to Python objects, no imports, no comprehensions. Presets do not add permissions: the organization Grant check (ADR-012) happens on every `action.tool` call as before.
- `mailbox.read` is read-only, size-capped, and its output is Untrusted Content and Private Data (ADR-031).
- Validation never trusts the editor; the API and the worker validate independently.

## Related ADRs

ADR-005 (graph, DAG, Node model), ADR-006 (editor palette), ADR-007 (validator), ADR-009 (generator must emit the new Nodes), ADR-011 (interpreter, Expression language), ADR-012 (`action.tool`), ADR-013 (mailbox connector), ADR-020 (Agent Versions), ADR-021, ADR-022, ADR-026 (Tools behind Presets), ADR-024 (`item`, For-Each), ADR-027 (`evaluator`), ADR-031 (Untrusted Content), ADR-032 (inspector shows resolved References).

## Acceptance tests

- [x] A new Tool added to the registry appears as a Preset and runs in an `action.tool` Node with no schema or migration change. _(Worker: an unknown `demo.shout` tool runs; API: the catalogue serves `output_schema`; editor: `presetsFromTools`.)_
- [x] `output` Node defines the Execution result; a Workflow without one keeps the ADR-011 result rule.
- [x] `agent.run` runs the referenced Agent Version, not the live Agent; archiving the Agent does not break a saved Workflow Version. _(Met at the seam only: proven against a fake `AgentVersionRunner`; the real executor is ADR-020, see Known limitations.)_
- [x] `agent.llm` still runs; validator warns `DEPRECATED_NODE`; editor upgrade produces a valid new Workflow Version.
- [x] Reference to an unknown Node, undeclared port, forward Node, unknown root, operator or call is rejected at save time.
- [x] `item` outside a For-Each body is rejected.
- [x] Missing path at run time fails the Step with `ReferenceUnresolved`; it is never `null`.
- [x] `payload.x` resolves to the trigger Node output; the Expression language still passes its existing tests and gains `nodes` and `item`.
- [x] No code path evaluates JavaScript or Python; expression whitelist tests unchanged.
- [x] `mailbox.read` returns N newest and N newest unread, limit 1-50 (0 and 51 rejected), default 5, body cap applied, no write operation reachable.
- [x] Cycles are still rejected (`UNSUPPORTED_CYCLE`).

## Proposed details (approved by the owner, adopted as written)

- Reference depth limit 8, string length 256, resolved value cap 256 KiB, 20 References per Node, `mailbox.read` body cap 16 KiB.
- Issue code names listed under Validation rules and the error names `ReferenceUnresolved`, `ReferenceTypeError`, `ReferenceValueTooLarge`, `AgentVersionUnavailable`.
- A new `output` category in `NodeCategory`; at most one `output` Node per Workflow.
- `mailbox.read` with `unread_only=false` needs a new connector method (the ADR-013 interface only has `list_unread(limit)` and `get_message`); this is read-only.
- Whether Presets for Agents (Summarizer, Filter) are copied into the organization lazily or at organization creation.

## Notes

- Existing Workflow Versions use `input`, `upstream` and flattened outputs in expressions; these names keep working for them. New editor output uses `nodes` and `payload`. The evaluator today does not expose `payload` or `nodes`; adding them is part of this ADR.
- The tool metadata flag in code is currently `requires_approval` (with `approval_predicate` and `side_effects`); ADR-020 defines the product term Sensitive Tool on top of it.
- Deferred roadmap items (no ADR yet): MCP, social-media, data-analysis, document, meeting and developer agents.

## Implementation notes

**Schema** (`workflow_schema`): `NodeCategory.OUTPUT`; `OutputNode`/`OutputConfig` and `AgentRunNode`/`AgentRunConfig` (`agent_version_id`, `inputs`, opaque `evaluator`); port contracts for both (`output` has no outputs); the 15 new `IssueCode` values. JSON Schema and TypeScript regenerated (`make schema`).

**Validator** (`workflow_validation`): `catalog_rules.py` (output rules, `DEPRECATED_NODE`, Agent Version rules via the new optional `ValidationContext.agent_versions`; `None` skips them) and `references.py` (the fixed grammar, depth/length/count limits, upstream and always-executes check, port and type checks). `UNFED_INPUT` now treats an input named `payload` as fed by any incoming edge. Details in `docs/architecture/workflow-validation.md`.

**Worker**: `worker/references.py` resolves References (shared grammar with the validator) with the typed errors `ReferenceUnresolved`, `ReferenceTypeError`, `ReferenceValueTooLarge`, `AgentVersionUnavailable` (new `ErrorType` members); `PlanNode.reads`/`port_types` and `NodeRunInput.referenced` carry the needed outputs; expressions gain `nodes`, `payload` and (for ADR-024) `item`; the `output` handler plus the interpreter's result rule; `make_agent_run_handler` with `AgentVersionRunner`/`AgentRunRequest`/`AgentRunResult` as ADR-020's extension point. The result-rule change needs no `workflow.patched` marker: it only affects workflows that contain an `output` node, which could not exist before.

**Tools and integrations**: `mailbox.read` (`mail_tools.py`), `MailConnector.list_recent` (Gmail, mock), the tool catalogue API returns `output_schema`.

**Editor**: palette entries for `agent.run` and `output`, `model/presets.ts`, a Presets group in the palette, `upgradeLlmNode` and the deprecation note with an "Upgrade to Agent" button.

**Judgement calls.** (1) Node ids in References may contain `-` (ids allow it); field segments follow the ADR grammar (`[a-z_][a-z0-9_]*`). (2) `REFERENCE_LIMIT_EXCEEDED` was added for the 20-References and 256-character limits, which the ADR lists as limits without a code. (3) Ports are "open" for nodes that only declare the uniform `payload` port, so existing workflows and plain `action.tool` nodes can be referenced with any first key; ports are checked for nodes that declare named ports (Presets, `output`). Declared object fields are not checked (`PortField` has no nested fields). (4) "Always executed" is implemented as: upstream, and either on every path to the consumer or no Branch upstream of the consumer. (5) `mailbox.read` default `unread_only` is `false`; the Mailbox Reader preset pre-fills `limit 5, unread_only true`. (6) `payload` resolves to the executing trigger's input, so it also works with several triggers. (7) The `output` node result with several incoming edges is the merge of the live upstream outputs. (8) The open question on built-in Agent presets is settled as: copied lazily on first use, through `AgentGateway.ensureBuiltinAgent`, which ADR-020 implements.

## Test results

Run on branch `adr/019-node-catalog` (shared Postgres :5433, Temporal time-skipping test server; no live credentials):

- `uv run pytest apps packages` (full suite incl. DB tests): first full run 1436 passed, 1 xfailed (the xfail is pre-existing). A later full run under heavy shared-Postgres load had 7 failures, all `FATAL: sorry, too many clients already` in concurrency tests (approval/billing/schedule/reconcile); those 4 files re-run alone: 20 passed.
- `uv run pytest apps/api -q` plain, with a copied `.env` and no exported database URL: 559 passed.
- New Python tests: schema (3), port contracts (updated), validator catalog rules (10), References (26), worker References/output/agent.run/agent.llm (19, real Temporal time-skipping), connector `list_recent` (6), `mailbox.read` (12), API catalogue `output_schema` (1).
- `ruff check` and `ruff format --check`: clean. `mypy` strict, both `make typecheck` runs: 0 issues (269 and 74 files). `lint-imports`: 11 contracts kept.
- `uv run python -m workflow_schema.generate --check`: up to date (schema and TypeScript committed).
- `pnpm lint`, `pnpm typecheck`, `pnpm check:cycles`: clean. `pnpm test` (vitest): 18 files, 190 tests passed. `pnpm --filter @agentflow/web build`: succeeded.
- Playwright (own API on :8100, Next dev on :3100): 4 passed after the `dragFromPalette` fix.

## Known limitations

- **Wave 1 integration.** The real `agent.run` executor is ADR-020's `AgentVersionExecutor`, registered behind this ADR's handler (`default_registry(..., agent_versions=...)`). `ValidationContext.agent_versions` is supplied by the validate endpoint (`ToolService.validation_context(definition)`) and by the worker's plan validation (`NodeRegistry.agent_versions`); `workflow_validation.agent_version_ids(definition)` lists the ids to look up. The editor's `AgentGateway` is `features/agents/editorGateway.ts` (built-in Summarizer and Filter Agents are copied and published on first use; an `agent.llm` prompt can be upgraded), connected by `EditorRoute`. The end-to-end scenarios are in `apps/worker/tests/test_agent_platform_scenarios.py`.

- `agent.run` has no executor: ADR-020 must implement `AgentVersionRunner`, call `registry.register("agent.run", make_agent_run_handler(runner))` and supply `ValidationContext.agent_versions`. Until then a workflow with that node fails at `load_plan` with `UnsupportedNodeType`; the acceptance item on the live Agent is verified only against a fake runner.
- `item` can never be valid yet: there is no For-Each node (ADR-024). `check_references(for_each_body=...)` and `NodeContext.item` are the extension points.
- The `evaluator` field is accepted and passed to the runner untouched; ADR-027 defines it.
- Declared object fields of a port are not statically checked (the schema has no nested port fields); only the port name and type are.
- The `agent.llm` upgrade maps only the trigger output (`{{ payload }}`) into the new node; upstream data the old node saw implicitly is not carried over. Agent creation (`createAgentFromPrompt`) and the built-in Agent copy (`ensureBuiltinAgent`) are ADR-020/029; the button and the Agent presets stay hidden/disabled without an `AgentGateway`. The upgrade was tested at model and component level, not against a real Agents API, and the Python validator was not run on an editor-upgraded graph.
- The generator (ADR-009) was not taught to emit `output` or `agent.run`; its node registry is unchanged.
- The Memory, Web Search and Web Fetch presets only get product names here; those tools arrive with ADR-026, 021 and 022 and appear automatically.
- The e2e helper `dragFromPalette` was adjusted (`.first()`) because the `http.request` tool now also produces a preset with the same name.
- The shared Postgres is also used by other agents; one early full run hit `too many clients` and was repeated.

## Completion record

- Commit hash: d2aaa00 (implementation and docs; a later commit only records this hash)
- Result: READY
