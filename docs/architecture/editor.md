# Visual workflow editor (ADR-006)

A full-screen editor built on `@xyflow/react` that edits the canonical ADR-005 graph. The frontend
never executes workflows: **Test** is permanently disabled until the execution API of ADR-011
exists, and the backend validates everything again.

## Routes

| Route                                   | Purpose                                                              |
| --------------------------------------- | -------------------------------------------------------------------- |
| `/login`                                | Minimal sign-in (dev provider: enter an existing user's email)       |
| `/workflows`                            | List and create workflows of the user's first organization, sign out |
| `/editor/{organizationId}/{workflowId}` | The editor                                                           |
| `/api/session` (POST, DELETE)           | Login / logout, sets or clears the session cookies                   |
| `/api/backend/{path}`                   | Authenticated proxy to the FastAPI backend                           |

## State: canonical vs visual

```text
features/editor/model/editorState.ts
  EditorState
    document   canonical ADR-005 graph + undo/redo history + savedGraph (+ drag base)
    view       viewport (pan/zoom), selected node/edge   <- never saved, never undone, never "dirty"
```

- Everything is a pure function `(EditorState, args) -> EditorState` (`addNode`, `removeNodes`,
  `connect`, `removeEdges`, `updateNodeConfig`, `renameNode`, `autoLayout`, `undo`, `redo`, ...).
  React only holds one `EditorState` in `useState`; the model has no React dependency.
- Node positions are stored in the **document** because ADR-005 puts them in `metadata.position`.
  The viewport and selection are in `view` and cannot reach a saved version: `serializeWorkflow`
  reads only `document.graph`.
- Undo/redo keeps graph snapshots (limit 100). A drag is one undo step: `previewMove` updates
  positions without history and `commitMove` records the drag start on drop.
- `isDirty` compares the graph with `savedGraph` (deep equality), so undoing back to the saved graph
  clears the unsaved indicator.

## Node contracts and connection validation

`model/catalog.ts` is the single table of node types: palette group (Triggers, AI Agents, Actions,
Conditions, Approvals), default config, typed input/output ports, config form fields and outgoing
handles (condition: `true` / `false`). Port contracts are not defined there: they come from the one
canonical table `workflow_schema.ports.PORT_CONTRACTS` (Python), rendered by `make schema` into
`packages/workflow-schema/src/generated/port-contracts.ts` and checked for drift by pytest. Every
node takes one `payload` input (triggers none) and produces one `payload` output; the generator's
`assemble.py` reads the same table, so editor and generator cannot disagree.
`model/connections.ts#checkConnection` refuses an edge when:
a node is unknown or connected to itself, the target is a trigger, the source handle is not
valid for the node, the same edge exists, it would create a cycle, or the declared type of the
source's output port cannot feed the declared type of the target's input port, whatever the port
names (equal, `any`, or `integer` into `number` are compatible - the ADR-007 rule). React
Flow's `isValidConnection` uses the same function, so invalid targets are not offered while dragging.
The backend engine remains the authority.

## Save, validate, publish

| Action   | What happens                                                                                      |
| -------- | ------------------------------------------------------------------------------------------------- |
| Save     | Serialize, validate with `validateWorkflowGraph`, `POST .../versions` (a new immutable version)   |
| Validate | `POST .../validate` runs the ADR-007 engine; issues are listed and counted on the offending nodes |
| Publish  | Validate on the server; if there are errors stop, otherwise save a new immutable version          |
| Test     | Disabled (`aria-disabled`) with an explanation; no execution code exists in the frontend          |

There is no mutable draft in the database (no migration was added), so every save is a new version
and publish is "save, but only when the engine reports no errors". Loading takes
`GET .../versions/latest`; a definition that does not match the ADR-005 schema is refused with an
error instead of being repaired (for example the legacy seeded demo workflow).

## API added

All under `/organizations/{org}/workflows/{workflow_id}`, authorized per ADR-004 (Editor and above write,
Viewer reads) and organization-scoped (a workflow of another organization is a 404):

| Route                    | Role    | Behaviour                                                                        |
| ------------------------ | ------- | -------------------------------------------------------------------------------- |
| `POST /versions`         | Editor+ | Body `{definition}` must parse as `WorkflowGraph` (422 otherwise); `create_next` |
| `GET /versions`          | Viewer+ | Version summaries, oldest first                                                  |
| `GET /versions/latest`   | Viewer+ | Newest version with its definition, 404 if none                                  |
| `GET /versions/{number}` | Viewer+ | One version                                                                      |
| `POST /validate`         | Viewer+ | Raw definition in, `ValidationReport` out; nothing is stored                     |

Saves write an audit entry (`workflow.version_created`). Structural conformance is enforced on save;
semantic findings (no trigger, unreachable nodes, ...) do not block saving a draft, only publishing.

## Authentication in the browser

Tokens are never visible to page JavaScript, never in URLs and never in `localStorage`.

- `POST /api/session` takes only an email; the server builds the dev credential `dev:<email>` and
  calls `/auth/login`. The access and refresh tokens are stored in `httpOnly`, `SameSite=Strict`
  cookies scoped to `/api` (`Secure` in production builds, override with `COOKIE_SECURE`).
- `/api/backend/*` is a Next.js route handler (no CORS needed: the browser only talks to its own
  origin). It allows only `organizations/**` and `auth/me`, turns the cookie into a bearer header,
  rotates the refresh token on a 401 and retries, and rejects cross-site writes.
- Refresh is single-flight per refresh token: parallel requests that all get a 401 share one
  `/auth/refresh` call (rotating tokens would otherwise revoke the session), a successful result is
  reused for 30 seconds by late requests still carrying the old cookie, and the cookies are cleared
  when the refresh is refused (not when the API is merely unreachable: that answers 502).
- Each decoded path segment is re-encoded (`encodeURIComponent`) before joining the upstream URL, so
  `?`, `#` or `%` inside a segment stay path data; `.`, `..`, `/` and `\` segments are refused.
- A non-GET request must carry `Origin` or `Sec-Fetch-Site`; `Sec-Fetch-Site` must be
  `same-origin` and `Origin` must equal the server-only `PUBLIC_ORIGIN` (for example
  `https://app.example.com`). Only when `PUBLIC_ORIGIN` is unset (local development) does it fall
  back to comparing with the Host header, which a client can influence: set it in production.
- The upstream URL comes from the server-only `API_URL` variable (default `http://localhost:8000`).

## Execution routes (ADR-032)

The web app also has read-only Execution screens (details in `observability.md`): `/executions/{organizationId}` (list, filters, "Load more") and `/executions/{organizationId}/{executionId}` (header, Timeline, inspector), linked from the workflows page. They live in `features/executions` (pure `model/` separate from `components/`, as the editor does) and call the API only through the BFF. Two BFF additions: the buffering proxy refuses event streams, and `app/api/stream/...` streams them with the bearer header taken from the session cookie. Nothing on these screens starts, approves or changes anything; the editor's Test button stays disabled.

## Keyboard and accessibility

Ctrl/Cmd+S save, Ctrl/Cmd+Z undo, Ctrl/Cmd+Shift+Z or Ctrl/Cmd+Y redo, Delete or Backspace remove the
selected node or edge, Ctrl/Cmd+Shift+L auto-layout. Text-editing keys keep their native meaning
inside fields (only Save works there). Palette entries are real buttons: Enter or click adds a node, so
dragging is optional. The toolbar is a labelled `toolbar`; the unsaved indicator is a `role="status"`
region; Test uses `aria-disabled` plus `aria-describedby` so it stays focusable; every field has a
label; React Flow provides keyboard focus and arrow-key movement for nodes.

## Auto-layout

`@dagrejs/dagre` (pinned), left-to-right layers, fixed node box (220 x 84). One undo step.

## Tests (the confirmed seams)

0. BFF route handlers (Vitest, `fetch` and cookies stubbed): `app/api/backend/[...path]/route.test.ts`
   (path rules, encoding, query forwarding, method set, origin check, concurrent-401 refresh) and
   `app/api/session/route.test.ts` (cookie attributes: httpOnly, SameSite=Strict, path `/api`, Secure in
   production builds).
1. Editor state logic (Vitest): `features/editor/model/*.test.ts`, including
   `generatedGraphs.test.ts` (every graph in `packages/workflow-schema/fixtures/generated`, produced
   by the generator, opens with no connection errors) and `EditorScreen.test.tsx` (an edit made
   while a save is in flight stays unsaved).
2. Components and accessibility (Testing Library): `features/editor/components/*.test.tsx`.
3. Playwright end-to-end: `apps/web/e2e/editor.spec.ts`.
4. Save/load contract through the API: `apps/api/tests/db/test_workflow_versions.py`.

### Running the end-to-end suite

Needs Postgres and `AGENTFLOW_DATABASE_URL` (for example
`postgresql+psycopg://agentflow:agentflow_dev_only@localhost:5433/agentflow`), plus
`pnpm exec playwright install chromium` once:

```bash
pnpm --filter @agentflow/web test:e2e
```

Playwright starts its own servers from this checkout and never touches the Docker stack:
`apps/web/e2e/support/api_server.py` creates a throwaway database, migrates and seeds it, serves the
API on :8100 and drops the database on shutdown; `next dev` runs on :3100 with `API_URL` pointing at it.

## Node catalog, Presets and the agent.llm upgrade (ADR-019)

- The palette has two new node types: **Agent** (`agent.run`, an Agent Version id field) and **Output** (no outputs, so it cannot start an edge). `agent.llm` is labelled deprecated.
- **Presets** (`model/presets.ts`) are editor-only templates, never saved. `presetsFromTools` builds one per entry of `GET /organizations/{id}/tools`: the label (Web Search, Web Fetch, Mailbox Reader, Memory read/write have product names), the tool's input defaults as `arguments`, and typed output ports from the tool's `output_schema`. A tool added to the registry therefore shows up with no editor change; the saved node is a plain `action.tool`. Click or press Enter to add (presets are not draggable).
- **Agent presets** (Summarizer, Filter) are disabled until `EditorScreen` is given an `agents: AgentGateway` (ADR-020 implements `ensureBuiltinAgent` and `createAgentFromPrompt`); they then produce `agent.run` nodes.
- **Upgrade**: a selected `agent.llm` node shows a deprecation note and, when `agents` is given, "Upgrade to Agent". `upgradeLlmNode` keeps id, position, label, execution settings and edges, sets `agent_version_id` and `inputs: {input: "{{ payload }}"}` (the old node saw the trigger input and upstream data implicitly; upstream data is not mapped), as an undoable edit. Saving creates a new Workflow Version; the old one is untouched.

## Control flow in the editor (ADR-024)

- **Palette.** A "Control flow" group with Join and For-Each; Branch stays under Conditions.
- **Branch** (`ControlFlowPanels.tsx`, `model/editorState.ts`). "Use ordered cases" converts a two-way Branch (`true` stays the first case, `false` edges move to `else`). Cases can be added (up to 10), renamed (their edges follow), edited, reordered (the first true case wins) and removed (their edges go). The node shows one handle per case plus `else`; `checkConnection` accepts only those handles.
- **Join.** Policy select; a paths panel lists the incoming edges and lets the `optional` flag be set (enabled for policy `optional`); optional edges are labelled on the canvas.
- **For-Each.** Items (a list Reference), max items, concurrency and failure policy as fields; the body is edited as an ordered chain (add a non-trigger, non-output node, move, remove, edit its text fields; one entry and one exit by construction, at most 20 nodes). A body that is a general sub-graph (from the generator or JSON) shows a JSON editor instead. The canvas shows the body size on the node; body nodes are not drawn.
