import { describe, expect, it } from "vitest";

import { addNode, createEditorState, removeNodes } from "./editorState";

const empty = () => createEditorState({ schema_version: "1.0", nodes: [], edges: [] });

describe("adding and removing nodes", () => {
  it("adds a node with the contract defaults of its type at the dropped position", () => {
    const state = addNode(empty(), "action.http", { x: 120, y: 80 });

    const [node] = state.document.graph.nodes;
    expect(node).toMatchObject({
      type: "action.http",
      category: "action",
      config: { method: "GET", url: "" },
      metadata: { position: { x: 120, y: 80 } },
    });
    expect(node?.inputs?.map((p) => p.name)).toEqual(["payload"]);
    expect(node?.outputs?.map((p) => p.name)).toEqual(["payload"]);
  });

  it("gives every added node a unique id", () => {
    let state = empty();
    state = addNode(state, "trigger.manual", { x: 0, y: 0 });
    state = addNode(state, "trigger.manual", { x: 0, y: 0 });

    const ids = state.document.graph.nodes.map((n) => n.id);
    expect(new Set(ids).size).toBe(2);
  });

  it("selects the node that was just added", () => {
    const state = addNode(empty(), "trigger.manual", { x: 0, y: 0 });

    expect(state.view.selectedNodeId).toBe(state.document.graph.nodes[0]?.id);
  });

  it("removes a node together with the edges attached to it", () => {
    let state = addNode(empty(), "trigger.manual", { x: 0, y: 0 });
    state = addNode(state, "action.http", { x: 200, y: 0 });
    const [a, b] = state.document.graph.nodes.map((n) => n.id) as [string, string];
    state = {
      ...state,
      document: {
        ...state.document,
        graph: { ...state.document.graph, edges: [{ id: "e1", source: a, target: b }] },
      },
    };

    state = removeNodes(state, [b]);

    expect(state.document.graph.nodes.map((n) => n.id)).toEqual([a]);
    expect(state.document.graph.edges).toEqual([]);
  });

  it("clears the selection when the selected node is removed", () => {
    let state = addNode(empty(), "trigger.manual", { x: 0, y: 0 });
    const id = state.document.graph.nodes[0]?.id ?? "";

    state = removeNodes(state, [id]);

    expect(state.view.selectedNodeId).toBeNull();
  });
});
