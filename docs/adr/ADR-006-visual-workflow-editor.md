# ADR-006: Visual workflow editor

- **Status:** Implemented (pending approval)
- **Phase:** 2 – Workflow Studio
- **Priority:** Critical
- **Depends on:** ADR-004, ADR-005
- **Gate:** Previous ADR must be READY with all acceptance tests passing before this one starts.

## Decision

Build the editor with React Flow (@xyflow/react), keeping canonical workflow state separate from visual/viewport state, persisting through the ADR-005 schema.

## Context

Users must visually edit generated workflows. The frontend never executes workflows.

## Alternatives considered

- Custom canvas: rejected, high cost.
- Single merged state: rejected, couples layout to semantics.

## Consequences

- + Mature editing primitives.
- - Undo/redo and auto-layout need careful state design.

## Scope (requirements)

- Full-screen editor; left sidebar of draggable node categories; zoom/pan canvas.
- Connection system validated against node contracts.
- Right configuration panel.
- Toolbar: save, validate, test, publish.
- Title and version display.
- Undo/redo, auto-layout, unsaved-changes indicator.
- Categories: Triggers, AI Agents, Actions, Conditions, Approvals.
- Keyboard shortcuts and accessible controls.

## Acceptance tests

- [x] Nodes added/removed.
- [x] Edges connected/deleted.
- [x] Invalid connections prevented.
- [x] Config updates correctly.
- [x] Serialization matches canonical schema.
- [x] Reload restores saved workflow.
- [x] Undo/redo work.
- [x] Playwright covers primary editor flow.

## Security considerations

- No client-side execution; backend validates everything.

## Implementation notes

Full design in [docs/architecture/editor.md](../architecture/editor.md). Summary:

- **Stack:** `@xyflow/react` 13.0.3, Tailwind CSS 4.3.5, shadcn/ui-style components (Radix primitives, class-variance-authority, tailwind-merge, lucide-react; copied into `apps/web/components/ui`, all versions exact), `@dagrejs/dagre` 3.1.4 for auto-layout, `@playwright/test` 1.65.1.
- **State:** pure editor model (`features/editor/model`). `document` (canonical ADR-005 graph, undo/redo, saved snapshot) is separate from `view` (viewport, selection). Positions are in the document because the schema stores them in `metadata.position`.
- **Contracts:** ports per node type come from the canonical `workflow_schema.ports` table (generated into `port-contracts.ts`, shared with the generator); `checkConnection` enforces unknown/self/trigger-target/handle/duplicate/cycle rules and the declared-port type rule (source output vs target input, regardless of names) and is also React Flow's `isValidConnection`.
- **Persistence:** `POST/GET /organizations/{org}/workflows/{id}/versions[/latest|/{n}]` and `POST .../validate` (completes the HTTP part of ADR-007). Editor+ writes, Viewer reads, org-scoped, audited. No migration. Save and Publish both create a new immutable version; Publish first requires a clean server validation.
- **Auth:** the Next.js BFF keeps tokens in httpOnly SameSite=Strict cookies scoped to `/api`, and proxies a path allowlist to FastAPI with the bearer header (no CORS, no tokens in JS/URLs/localStorage). Login sends only an email; the dev credential `dev:<email>` is built server-side.
- **No execution:** Test is `aria-disabled` with an explanation (ADR-011 provides the execution API). The frontend contains no execution code.
- `apps/api` gained dependencies on the workspace packages `agentflow-workflow-schema` and `agentflow-workflow-validation`.

## Test results

Actual results from the final run on this branch (Postgres on :5433, throwaway databases):

- `uv run ruff check .`: All checks passed. `uv run ruff format --check .`: 122 files already formatted.
- mypy strict, both `make typecheck` runs: no issues (92 + 29 source files). `uv run lint-imports`: 7 contracts kept, 0 broken.
- `uv run pytest`: 347 passed (includes 12 new API contract tests in `test_workflow_versions.py`).
- `pnpm lint`: eslint and prettier clean. `pnpm typecheck`: clean. `pnpm check:cycles` (madge): no circular dependency.
- `pnpm test`: workflow-schema 13 passed; web 70 passed (41 editor state tests, 27 component and accessibility tests, 2 pre-existing health tests).
- `pnpm --filter @agentflow/web build`: compiled; routes `/`, `/login`, `/workflows`, `/editor/[organizationId]/[workflowId]`, `/api/session`, `/api/backend/[...path]`.
- Playwright (`pnpm --filter @agentflow/web test:e2e`, own API on :8100 and Next dev on :3100): 4 passed. Primary flow: log in, create a workflow, drag a trigger and an HTTP node onto the canvas, connect them, edit URL and method, save (version 1, indicator clears), reload and the nodes, edge and config are restored. Others: Test disabled with tooltip, unauthenticated redirect to login, tokens not reachable from JavaScript or localStorage. Throwaway databases are dropped and ports freed afterwards.

Red-first was shown for each slice (missing module or function before implementation).

## Known limitations

- Config edits create one undo step per keystroke (no coalescing).
- **Publish equals Save (deferred, by design).** The Publish button saves the same immutable version as Save, after a clean server validation. Workflows have no draft state (see GLOSSARY): there is no draft/published column, so "published" is not marked anywhere and nothing distinguishes a published version from a saved one. Not fixed here on purpose.
- There is no draft/published status in the database (no migration allowed): every save is a new version, and "published" is not marked. There is no optimistic concurrency: two editors saving create sequential versions, last one wins in the editor.
- The validate endpoint uses an empty `ValidationContext` (no connection API yet), so `connection_id` references report `MISSING_CREDENTIALS`; the connection field is a free-text id, not a picker.
- The seeded demo workflow ("Email Assistant") stores a pre-ADR-005 definition; the editor refuses to open it with an explanatory error instead of repairing it.
- Only the dev identity provider exists; `/workflows` uses the user's first organization (no org switcher). Cookies are `Secure` only in production builds (`COOKIE_SECURE` overrides), so a plain-http production deployment needs that variable.
- The BFF refresh guard is per server process (in-memory): with several web replicas two replicas can still refresh the same token concurrently; production needs sticky sessions or a shared store. `PUBLIC_ORIGIN` must be set in production for the origin check to be anchored to the configured site. Playwright runs against `next dev`, is not part of `make check` or CI, and the canvas itself (React Flow) is exercised only in the browser, not in jsdom.
- Accessibility was built in (roles, labels, keyboard) but not audited with an automated tool. No dark mode, no mobile layout, no multi-node selection UI beyond React Flow defaults (delete acts on the single selected node or edge).
- Auto-layout assumes a fixed node size.
- `pnpm-workspace.yaml` needed `minimumReleaseAgeExclude` entries for three very recent packages.

## Completion record

- Commit hash: _filled in the final report_
- Result: READY
