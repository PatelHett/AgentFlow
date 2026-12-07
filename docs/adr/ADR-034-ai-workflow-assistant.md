# ADR-034: AI workflow assistant (chat builder and node field fill)

- **Status:** Proposed
- **Phase:** 3 – AI Intelligence
- **Priority:** High
- **Depends on:** ADR-009 (generator), ADR-019 (node catalog), ADR-020 (agents), ADR-023 (LLM providers), ADR-024 (control flow), ADR-033 (connections)

## Decision

Add two AI aids to the workflow editor, both **proposal-only**:

1. **Chat builder.** A chat panel in the editor. The person describes a workflow; the assistant
   proposes a graph; the person refines it over several turns ("also add an approval step"). Each
   proposal is shown on the canvas only when the person clicks **Apply**, and it is saved only when
   they click **Save**. Nothing is ever run.
2. **AI field fill.** On a selected node, a small prompt box ("what should this node do?") fills
   that node's settings (prompt, tool, tool arguments, cron, expression, inputs with
   `{{ nodes.<id>.output.<field> }}` references). The suggestion is shown as a diff the person
   accepts or discards.

## Context

ADR-009 built a one-shot generator API that the web app never called. Its node allow-list is the
eight ADR-005 types: it cannot emit Agent (`agent.run`), Webhook, Join, For-Each or Output nodes,
and knows nothing of tool argument schemas (e.g. `mailbox.read {limit, unread_only}`). New nodes
start with empty settings people must fill by hand, which is the slowest part of building.

## Alternatives considered

- Auto-apply AI output to the canvas: rejected, proposals stay explicit (ADR-009 boundary).
- A free-form chat that edits the stored workflow: rejected, the model never writes state.
- One endpoint for both features: rejected, field fill needs a small, fast, node-scoped call.

## Consequences

- + Much faster authoring; newcomers can build without knowing node configs.
- - LLM quality varies; every output is validated and can be wrong in content, never in shape.
- Amendment (2026-12): the chat builder may now propose `control.for_each` with a body. The model
  writes the body's nodes and edges like top-level ones; `assemble` builds them with the same
  config checks (granted tools, published Agents, no `connection_id`/`model`), allows only
  transform, tool, HTTP, `agent.run`, branch, approval and join nodes in a body (no nesting, no
  triggers/output/`agent.llm`), keeps ids unique across the graph and counts body nodes toward the
  30-node limit. `{{ item }}` and the one-entry/one-exit body shape are checked by the ADR-024
  validator as for hand-built bodies. Field fill still refuses `control.for_each` (422).

## Contracts (shared by API and web)

### Chat builder: `POST /organizations/{org}/workflows/generate` (extended, backward compatible)

Request:
```json
{
  "description": "read my 5 unread emails and summarize them",
  "history": [{"role": "user" | "assistant", "content": "..."}],
  "current_graph": { "schema_version": "1.0", "nodes": [...], "edges": [...] } | null
}
```
- `history`: earlier turns, oldest first, at most 20 items, each at most 4000 chars. Optional.
- `current_graph`: the canvas the person is refining. Optional; when present the proposal is a
  revision of it (node ids kept where the node is unchanged).
- The ADR-009 one-field request (`{"description"}`) keeps working.

Response: the ADR-009 `WorkflowProposal` plus one field:
```json
{ "graph": {...}, "explanations": [...], "warnings": [...], "clarification_questions": [...],
  "validation": {...}, "reply": "One or two sentences for the chat transcript." }
```

### Field fill: `POST /organizations/{org}/workflows/suggest-config`

Request:
```json
{
  "node_type": "action.tool",
  "node_id": "mail_1",
  "instruction": "read my 5 newest unread emails",
  "current_config": { ... },
  "graph": { "schema_version": "1.0", "nodes": [...], "edges": [...] }
}
```
Response:
```json
{ "config": { ... }, "explanation": "One sentence.", "warnings": ["..."] }
```
- `config` is validated against the node type's config model and, for `action.tool`, the tool's
  input schema; an invalid model answer is a 422 with a plain message, never a partial config.
- References may only name nodes upstream of `node_id` in `graph`.

Both endpoints: Editor role or above, the `generation` rate-limit bucket, the organization's
default LLM provider (ADR-023); 503 `PROVIDER_NOT_CONFIGURED` when none.

## Scope (requirements)

- Generator allow-list extended to: `trigger.webhook`, `agent.run`, `control.join`, `output`
  (plus the existing eight). `control.for_each` is out of scope for now (see Known limitations).
  `agent.run` may only reference a **published** Agent Version of this organization; the prompt lists them (name, id, purpose).
- `action.tool` may only name tools **granted** to the organization; the prompt carries each
  granted tool's input schema; arguments are validated against it.
- `connection_id` is never chosen by the model; tool nodes needing a connection get a warning
  "select a connection" (the person picks one in the editor).
- Multi-turn: history and the current graph go to the model as data.
- Web: a chat panel in the editor (toggle button in the toolbar) with transcript, input box,
  proposal card (explanations, warnings, clarifying questions, validation summary) and
  **Apply to canvas** (undoable, marks the editor dirty). Clarifying questions show as replies.
- Web: an "AI fill" box in the node settings panel with **Suggest**, a preview of the changes and
  **Apply** / **Discard**. Apply goes through normal editor state (undoable).

## Acceptance tests

- [x] Generator emits each new node type with a valid config; unknown types and tools rejected.
      (`control.for_each` excepted, see Known limitations.)
- [x] `agent.run` with an unpublished, archived or other-organization version id is rejected.
- [x] Tool arguments outside the tool's input schema are rejected.
- [x] Multi-turn: the current graph is revised, unchanged node ids are kept.
- [x] History/graph prompt injection does not change the allow-lists or authorization.
- [x] Field fill: valid configs per node type; references to non-upstream nodes rejected.
- [x] Viewer gets 403; no provider gets 503; rate limit applies.
- [x] Web: chat sends history and current graph; Apply puts the proposal on the canvas and is
      undoable; nothing is saved without Save.
- [x] Web: AI fill previews, Apply updates the node config (undoable), Discard leaves it unchanged.

## Security considerations

- All model output is untrusted: allow-lists live in code, every config is validated.
- History and graph text are untrusted data, delimited in the user message, never in the system
  prompt.
- The model never sees credentials, connection ids or other people's data.
- Nothing is saved or run by the assistant.

## Implementation notes

**Backend.**

- **Exact shapes.** Generate request (`app/schemas/generation.GenerateWorkflowRequest`):
  `description` (1..4000 after trim), `history: [{role: "user"|"assistant", content (<=4000)}]`
  (default `[]`, at most 20), `current_graph: object | null`. Response `WorkflowProposal`: `graph`,
  `explanations [{node_id, explanation}]`, `warnings [{kind, message}]`,
  `clarification_questions [str]`, `validation`, `reply: str` (always present, never empty).
  Suggest-config request (`SuggestConfigRequest`): `node_type`, `node_id`, `instruction`
  (1..2000 after trim), `current_config: object` (default `{}`), `graph: object`. Response
  `ConfigSuggestion`: `config`, `explanation`, `warnings: [str]`. `config` is the full dump of the
  node type's config model, so optional fields appear as `null` (e.g. `connection_id: null` when
  the current config has none).
- **Graphs are loose mappings.** `current_graph` and `graph` are not parsed as `WorkflowGraph`:
  the canvas is often half-filled (empty prompts) and must still be accepted. Only the shape
  (`nodes` and `edges` lists of objects) and size (100 nodes, 300 edges) are checked; content is
  untrusted data for the model.
- **Generator package.** `registry.py` adds `trigger.webhook`, `agent.run`, `control.join` and
  `output`. `rules.py` holds the deterministic checks both features share (`Allowances` built from
  the granted tools and the published Agents; `check_config`: the node type's config model, no
  `connection_id`/`model`, granted tool, tool arguments against the input schema through the new
  public `workflow_validation.tool_argument_errors`, a listed Agent Version, no `evaluator`).
  `revision.keep_unchanged_ids` is the code backstop for id keeping: a proposed node with a new
  id but the same type, label and config as exactly one unclaimed canvas node gets the canvas id
  back (edges and References follow); nodes with a canvas id keep the canvas position.
  `field_fill.FieldFiller` is the field fill; References are checked with the validator's own
  grammar (`find_references`, `parse_reference`) against the ancestors of `node_id`.
- **Prompt.** The system prompt stays a constant built from code (node catalogue, granted tools
  with their input schemas). The request is in `<user_request>`; history turns are
  `<untrusted source="message" id="history-N-<role>">`, the canvas
  `<untrusted source="bundle" id="current_graph">` (60,000 characters, then visibly truncated),
  published Agents `<untrusted source="bundle" id="published_agents">` (names and descriptions are
  written by members). For field fill: `current_config` and `graph` bundle blocks, Agents only for
  an `agent.run` node, tools only for an `action.tool` node.
- **API.** `GenerationService(session, scope, provider)` with `generate` and `suggest_config`;
  both check `workflow:write` first, then the provider (503), then read `assistant_context`:
  `ToolService.validation_context()` (granted tools, own connections) plus
  `AgentVersionRepository.published`: the latest version of every active Agent (at most 50) and
  versions already on the canvas that still belong to an active Agent of this organization. Those
  versions also go to the validator as `agent_versions`, so `agent.run` proposals validate.
- **Errors.** 503 now has a `code`: `PROVIDER_NOT_CONFIGURED` (no provider) or
  `PROVIDER_UNAVAILABLE` (configuration/transient error). Field fill: an unusable model answer or
  an unsupported request (e.g. `control.for_each`, node not in graph) is 422
  `{"detail": "The suggestion could not be used: <reason>.", "code": "SUGGESTION_INVALID"}`; the
  reason is written in code, never model output. Request-schema errors stay FastAPI's 422 (list
  `detail`). Generate keeps the ADR-009 502 for unusable model output.
- **Warnings.** A tool node that needs a connection gets `{"kind": "assumption", "message":
  "Node 'x' uses mailbox.read: select a connection for it in the node settings before running the
  workflow."}` (the ADR-009 kinds are unchanged); field fill adds "Select a connection for
  mailbox.read in the node settings." unless `current_config` already has one. The person's
  `connection_id`, `model` and `evaluator` are kept from `current_config` in a suggestion.
- **Gmail backstop.** `registry.TOOL_INTEGRATIONS` maps `mailbox.read` to Gmail and email; with
  that tool granted, the unsupported-integration warning is not added.

**Web: AI field fill.** `apps/web/features/editor/fill/`: `fillApi.ts` (`suggestConfig` on
`apiFetch`, `fillProblem` maps 422 detail / 403 / 429 / 503 `PROVIDER_NOT_CONFIGURED` / other to a
sentence, the 503 one links to Settings: LLM providers), `configDiff.ts` (changed fields in the
panel's order, JSON pretty-printed) and `AiFillBox.tsx` (prompt box with a per-type placeholder,
Suggest, diff preview, explanation, warnings, Apply / Discard). `ConfigPanel` renders it, keyed by
node id so a selection change drops a pending suggestion, only for nodes with settings and when
the `aiFill` prop is present and not read-only. The request carries `toCanonicalGraph(state)`, the
unvalidated canvas. Apply merges the suggested `config` through `onConfigChange` →
`updateNodeConfig`, one undo step; keys the model did not return (e.g. `connection_id`) are kept.
JSON fields re-seed when their value changes so an applied suggestion or an undo shows. `ApiError`
now carries the parsed error body (`body`).

**Web: chat builder.** `apps/web/features/editor/assistant/`: `chatApi.ts` calls the extended
`/workflows/generate` through the BFF proxy (`apiFetch`) with `description`, `history` (the newest
20 turns, oldest first, each trimmed to 4000 chars; an assistant turn is its `reply` plus any
clarifying questions) and `current_graph` (`toCanonicalGraph`, the unvalidated canvas, or null when
empty). `AssistantPanel.tsx` is a labelled region beside the node settings panel, opened by the
toolbar's "AI assistant" toggle (`aria-pressed`) and kept mounted while closed so the conversation
survives. The transcript is an `aria-live="polite"` log; each assistant turn shows the reply, the
clarifying questions as the assistant's own questions, and a proposal card (node explanations,
warnings, validation summary, **Apply to canvas**). Enter sends, Shift+Enter adds a line; the input
is disabled while waiting. Errors: 503 links to Settings: LLM providers, 403 says viewers cannot use
it, 429 says rate limited, anything else asks to try again; the failed message returns to the box.
Apply goes through `replaceDocument` in `editorState.ts` (one undo step, history and saved graph
kept, so the editor is dirty and nothing is saved until Save); `proposalGraph.ts` fills missing
edges and labels and auto-lays out the graph (dagre) when any node lacks a position. Apply asks for
confirmation (inline, not a browser dialog) only when the canvas has unsaved changes. Tests:
`chatApi.test.ts`, `AssistantPanel.test.tsx`, `proposalGraph.test.ts`, the ADR-034 block in
`EditorScreen.test.tsx` and the toggle in `Toolbar.test.tsx`; the endpoint is mocked with `fetch`
stubs.

## Test results

Backend, 2026-11-28 (local Postgres from docker, mocked LLM, no network):

```text
$ uv run pytest packages/workflow-generator -q
213 passed in 0.75s
$ uv run pytest apps/api/tests -q -k "generat or suggest"
50 passed, 753 deselected in 5.53s
$ uv run ruff check packages apps/api
All checks passed!
$ uv run ruff format --check packages apps/api
400 files already formatted
$ uv run mypy packages/workflow-generator apps/api/app
Success: no issues found in 142 source files
$ uv run lint-imports
Contracts: 11 kept, 0 broken.
$ uv run pytest packages -q
1740 passed, 1 xfailed in 6.47s
```

New backend tests: `packages/workflow-generator/tests/test_assistant_generation.py`,
`packages/workflow-generator/tests/test_field_fill.py`,
`apps/api/tests/db/test_workflow_suggest_config_endpoint.py`, the ADR-034 section of
`apps/api/tests/db/test_workflow_generation_endpoint.py`, and the suggest-config row in
`apps/api/tests/hardening/test_rate_limits.py`.

## Known limitations

Backend:

- Field fill refuses `control.for_each` (422): a body is not one form field. (The chat builder
  proposes For-Each since the 2026-12 amendment, see Consequences; nested For-Each is not proposed.)
- `condition.branch` is proposed in the two-way `expression` form only (edge handles `true` /
  `false`); the ADR-024 `cases` form may be accepted as a config but its case edges cannot be
  proposed.
- The model may not set an `agent.run` `evaluator`; field fill keeps the current one, otherwise
  it is added by hand.
- Only the latest version of each active Agent is offered (plus versions already on the canvas);
  at most 50 Agents are listed.
- Id keeping is best-effort: a node the model changed (even only its label) gets a new id unless
  the model reused the id itself. New nodes in a revision get grid positions that may overlap the
  canvas layout.
- Field fill checks References with the static grammar and the upstream rule only; port and type
  checks are left to the validation report of the workflow.
- A canvas over 60,000 characters of JSON reaches the model truncated (with a visible marker).

## Completion record
