import { describe, expect, it } from "vitest";

import {
  addNode,
  canRedo,
  canUndo,
  commitMove,
  createEditorState,
  isDirty,
  markSaved,
  previewMove,
  redo,
  undo,
  updateNodeConfig,
  type EditorState,
} from "./editorState";

const empty = (): EditorState => createEditorState({ schema_version: "1.0", nodes: [], edges: [] });
const count = (s: EditorState) => s.document.graph.nodes.length;

describe("undo and redo", () => {
  it("has nothing to undo or redo on a fresh document", () => {
    const state = empty();
    expect(canUndo(state)).toBe(false);
    expect(canRedo(state)).toBe(false);
    expect(undo(state)).toBe(state);
  });

  it("undoes and redoes adding a node", () => {
    const added = addNode(empty(), "trigger.manual", { x: 0, y: 0 });

    const undone = undo(added);
    expect(count(undone)).toBe(0);
    expect(canRedo(undone)).toBe(true);

    expect(count(redo(undone))).toBe(1);
  });

  it("undoes config edits one step at a time", () => {
    let state = addNode(empty(), "action.http", { x: 0, y: 0 });
    const id = state.document.graph.nodes[0]?.id ?? "";
    state = updateNodeConfig(state, id, { url: "https://a.example" });
    state = updateNodeConfig(state, id, { url: "https://b.example" });

    state = undo(state);

    expect(state.document.graph.nodes[0]?.config).toMatchObject({ url: "https://a.example" });
  });

  it("drops the redo history when a new change is made after undo", () => {
    let state = addNode(empty(), "trigger.manual", { x: 0, y: 0 });
    state = undo(state);
    state = addNode(state, "action.http", { x: 0, y: 0 });

    expect(canRedo(state)).toBe(false);
  });

  it("records a whole drag as a single undo step", () => {
    let state = addNode(empty(), "trigger.manual", { x: 0, y: 0 });
    const id = state.document.graph.nodes[0]?.id ?? "";

    state = previewMove(state, { [id]: { x: 10, y: 10 } });
    state = previewMove(state, { [id]: { x: 50, y: 60 } });
    state = commitMove(state);
    expect(state.document.graph.nodes[0]?.metadata.position).toEqual({ x: 50, y: 60 });

    state = undo(state);
    expect(state.document.graph.nodes[0]?.metadata.position).toEqual({ x: 0, y: 0 });
    expect(count(state)).toBe(1);
  });

  it("does not record a history step when a drag ends where it started", () => {
    let state = addNode(empty(), "trigger.manual", { x: 0, y: 0 });
    const id = state.document.graph.nodes[0]?.id ?? "";

    state = previewMove(state, { [id]: { x: 0, y: 0 } });
    state = commitMove(state);
    state = undo(state);

    expect(count(state)).toBe(0);
  });
});

describe("unsaved changes", () => {
  it("is clean when loaded, dirty after an edit, and clean after saving", () => {
    let state = empty();
    expect(isDirty(state)).toBe(false);

    state = addNode(state, "trigger.manual", { x: 0, y: 0 });
    expect(isDirty(state)).toBe(true);

    state = markSaved(state, state.document.graph);
    expect(isDirty(state)).toBe(false);
  });

  it("becomes clean again when the edit is undone back to the saved graph", () => {
    let state = addNode(empty(), "trigger.manual", { x: 0, y: 0 });
    state = markSaved(state, state.document.graph);
    state = addNode(state, "action.http", { x: 0, y: 0 });
    expect(isDirty(state)).toBe(true);

    expect(isDirty(undo(state))).toBe(false);
  });
});
