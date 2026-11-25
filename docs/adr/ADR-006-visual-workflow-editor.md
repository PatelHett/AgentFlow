# ADR-006: Visual workflow editor

- **Status:** Proposed (not implemented)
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

- [ ] Nodes added/removed.
- [ ] Edges connected/deleted.
- [ ] Invalid connections prevented.
- [ ] Config updates correctly.
- [ ] Serialization matches canonical schema.
- [ ] Reload restores saved workflow.
- [ ] Undo/redo work.
- [ ] Playwright covers primary editor flow.

## Security considerations

- No client-side execution; backend validates everything.

## Implementation notes

_To be completed after implementation._

## Test results

_To be completed after implementation (actual command output summary, not assumptions)._

## Known limitations

_To be completed after implementation._

## Completion record

- Commit hash: _pending_
- Result: _READY / BLOCKED_
