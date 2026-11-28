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

- Generator allow-list extended to: `trigger.webhook`, `agent.run`, `control.join`,
  `control.for_each`, `output` (plus the existing eight). `agent.run` may only reference a
  **published** Agent Version of this organization; the prompt lists them (name, id, purpose).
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

- [ ] Generator emits each new node type with a valid config; unknown types and tools rejected.
- [ ] `agent.run` with an unpublished, archived or other-organization version id is rejected.
- [ ] Tool arguments outside the tool's input schema are rejected.
- [ ] Multi-turn: the current graph is revised, unchanged node ids are kept.
- [ ] History/graph prompt injection does not change the allow-lists or authorization.
- [ ] Field fill: valid configs per node type; references to non-upstream nodes rejected.
- [ ] Viewer gets 403; no provider gets 503; rate limit applies.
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

(to be completed by the build)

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

## Known limitations

## Completion record
