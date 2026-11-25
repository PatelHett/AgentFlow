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
handles (condition: `true` / `false`). `model/connections.ts#checkConnection` refuses an edge when:
a node is unknown or connected to itself, the target is a trigger, the source handle is not
valid for the node, the same edge exists, it would create a cycle, or a same-named port has an
incompatible type (equal, `any`, or `integer` into `number` are compatible - the ADR-007 rule). React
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
  rotates the refresh token once on a 401 and retries, and rejects cross-site writes (Origin must
  match the host).
- The upstream URL comes from the server-only `API_URL` variable (default `http://localhost:8000`).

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

1. Editor state logic (Vitest): `features/editor/model/*.test.ts`.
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
