import type { WorkflowGraph } from "@agentflow/workflow-schema";
import { describe, expect, it } from "vitest";

import { buildNode } from "../model/catalog";
import {
  addNode,
  canUndo,
  createEditorState,
  isDirty,
  replaceDocument,
  undo,
} from "../model/editorState";
import { toCanonicalGraph } from "../model/serialization";

import { prepareProposalGraph } from "./proposalGraph";

const proposed: WorkflowGraph = {
  schema_version: "1.0",
  nodes: [
    buildNode("trigger.manual", "start", { x: 0, y: 0 }),
    buildNode("action.transform", "shape", { x: 300, y: 0 }),
  ],
  edges: [{ id: "e1", source: "start", target: "shape", source_handle: null }],
};

describe("replaceDocument (Apply to canvas)", () => {
  it("replaces the graph as one undoable step and marks the editor dirty", () => {
    const before = addNode(
      createEditorState({ schema_version: "1.0", nodes: [], edges: [] }),
      "trigger.manual",
      { x: 0, y: 0 },
    );

    const applied = replaceDocument(before, proposed);

    expect(applied.document.graph).toEqual(proposed);
    expect(isDirty(applied)).toBe(true);
    expect(canUndo(applied)).toBe(true);
    expect(undo(applied).document.graph).toEqual(before.document.graph);
  });

  it("keeps what was last saved, so nothing counts as saved until Save", () => {
    const loaded = createEditorState({ schema_version: "1.0", nodes: [], edges: [] });

    const applied = replaceDocument(loaded, proposed);

    expect(applied.document.savedGraph).toEqual(loaded.document.savedGraph);
    expect(isDirty(undo(applied))).toBe(false);
  });

  it("clears a selection that no longer exists", () => {
    const withSelection = addNode(
      createEditorState({ schema_version: "1.0", nodes: [], edges: [] }),
      "action.http",
      { x: 0, y: 0 },
    );

    const applied = replaceDocument(withSelection, proposed);

    expect(applied.view.selectedNodeId).toBeNull();
  });
});

describe("prepareProposalGraph", () => {
  it("keeps the proposal's own positions", () => {
    expect(prepareProposalGraph(proposed)).toEqual(proposed);
  });

  it("lays the graph out when a node has no position", () => {
    const missing = {
      schema_version: "1.0",
      nodes: proposed.nodes.map((n) => ({ ...n, metadata: { label: n.metadata.label } })),
      edges: proposed.edges,
    };

    const graph = prepareProposalGraph(missing);

    const [start, shape] = graph.nodes;
    expect(typeof start?.metadata.position.x).toBe("number");
    expect(shape?.metadata.position.x).toBeGreaterThan(start?.metadata.position.x ?? 0);
  });

  it("defaults missing edges and labels", () => {
    const bare = {
      nodes: [{ ...proposed.nodes[0], metadata: undefined }],
    };

    const graph = prepareProposalGraph(bare);

    expect(graph.schema_version).toBe("1.0");
    expect(graph.edges).toEqual([]);
    expect(graph.nodes[0]?.metadata.label).toBe("start");
  });
});

describe("toCanonicalGraph", () => {
  it("returns the canvas even when it does not validate yet", () => {
    const state = addNode(
      createEditorState({ schema_version: "1.0", nodes: [], edges: [] }),
      "action.http",
      { x: 0, y: 0 },
    );

    const graph = toCanonicalGraph(state);

    expect(graph.nodes).toHaveLength(1);
    expect(graph.edges).toEqual([]);
  });
});
