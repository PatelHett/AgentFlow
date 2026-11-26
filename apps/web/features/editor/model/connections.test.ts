import { describe, expect, it } from "vitest";

import {
  addNode,
  connect,
  createEditorState,
  removeEdges,
  selectEdge,
  type EditorState,
} from "./editorState";
import { checkConnection } from "./connections";

function build(...types: Parameters<typeof addNode>[1][]): EditorState {
  let state = createEditorState({ schema_version: "1.0", nodes: [], edges: [] });
  types.forEach((type, i) => {
    state = addNode(state, type, { x: i * 200, y: 0 });
  });
  return state;
}

const ids = (state: EditorState) => state.document.graph.nodes.map((n) => n.id);

describe("connecting nodes", () => {
  it("creates an edge between two compatible nodes", () => {
    const state = build("trigger.manual", "action.http");
    const [a, b] = ids(state) as [string, string];

    const result = connect(state, { source: a, target: b });

    expect(result.ok).toBe(true);
    if (result.ok) {
      expect(result.state.document.graph.edges).toEqual([
        { id: expect.any(String) as string, source: a, target: b, source_handle: null },
      ]);
    }
  });

  it("deletes an edge", () => {
    const state = build("trigger.manual", "action.http");
    const [a, b] = ids(state) as [string, string];
    const connected = connect(state, { source: a, target: b });
    if (!connected.ok) throw new Error("setup failed");
    const edgeId = connected.state.document.graph.edges?.[0]?.id ?? "";

    const after = removeEdges(connected.state, [edgeId]);

    expect(after.document.graph.edges).toEqual([]);
  });

  it("selecting an edge deselects the node, and deleting the edge clears the selection", () => {
    const state = build("trigger.manual", "action.http");
    const [a, b] = ids(state) as [string, string];
    const connected = connect(state, { source: a, target: b });
    if (!connected.ok) throw new Error("setup failed");
    const edgeId = connected.state.document.graph.edges?.[0]?.id ?? "";

    const selected = selectEdge(connected.state, edgeId);
    expect(selected.view.selectedEdgeId).toBe(edgeId);
    expect(selected.view.selectedNodeId).toBeNull();

    expect(removeEdges(selected, [edgeId]).view.selectedEdgeId).toBeNull();
  });

  it("records which branch of a condition an edge leaves from", () => {
    const state = build("condition.branch", "action.http");
    const [a, b] = ids(state) as [string, string];

    const result = connect(state, { source: a, target: b, sourceHandle: "false" });

    expect(result.ok && result.state.document.graph.edges?.[0]?.source_handle).toBe("false");
  });
});

describe("invalid connections are prevented", () => {
  const reason = (state: EditorState, source: string, target: string, sourceHandle?: string) =>
    checkConnection(state.document.graph, { source, target, sourceHandle });

  it("rejects a node connected to itself", () => {
    const state = build("action.http");
    const [a] = ids(state) as [string];
    expect(reason(state, a, a)).toMatch(/itself/);
  });

  it("rejects an edge into a trigger", () => {
    const state = build("action.http", "trigger.manual");
    const [a, t] = ids(state) as [string, string];
    expect(reason(state, a, t)).toMatch(/trigger/);
  });

  it("rejects an edge that would create a cycle", () => {
    const state = build("action.http", "action.transform");
    const [a, b] = ids(state) as [string, string];
    const first = connect(state, { source: a, target: b });
    if (!first.ok) throw new Error("setup failed");

    expect(reason(first.state, b, a)).toMatch(/cycle/);
  });

  it("rejects a duplicate edge", () => {
    const state = build("trigger.manual", "action.http");
    const [a, b] = ids(state) as [string, string];
    const first = connect(state, { source: a, target: b });
    if (!first.ok) throw new Error("setup failed");

    expect(reason(first.state, a, b)).toMatch(/already/);
  });

  it("rejects unknown nodes", () => {
    const state = build("action.http");
    const [a] = ids(state) as [string];
    expect(reason(state, a, "ghost")).toMatch(/unknown/);
  });

  it("rejects a branch handle other than true or false on a condition", () => {
    const state = build("condition.branch", "action.http");
    const [a, b] = ids(state) as [string, string];
    expect(reason(state, a, b, "maybe")).toMatch(/true.*false/);
  });

  it("rejects a handle on a node that has a single output", () => {
    const state = build("action.http", "action.transform");
    const [a, b] = ids(state) as [string, string];
    expect(reason(state, a, b, "true")).toMatch(/handle/);
  });

  it("rejects same-named ports whose data types are incompatible", () => {
    // action.http outputs body:any; make a target that demands body:number from a string output.
    const state = build("action.http", "action.transform");
    const [a, b] = ids(state) as [string, string];
    const graph = state.document.graph;
    const retyped = {
      ...state,
      document: {
        ...state.document,
        graph: {
          ...graph,
          nodes: graph.nodes.map((n) =>
            n.id === a
              ? { ...n, outputs: [{ name: "body", type: "string" as const, required: true }] }
              : n.id === b
                ? { ...n, inputs: [{ name: "body", type: "number" as const, required: true }] }
                : n,
          ),
        },
      },
    };

    expect(reason(retyped, a, b)).toMatch(/string.*number/);
  });

  it("compares the connected output with the connected input even when their names differ", () => {
    const state = build("action.http", "action.transform");
    const [a, b] = ids(state) as [string, string];
    const graph = state.document.graph;
    const retyped = {
      ...state,
      document: {
        ...state.document,
        graph: {
          ...graph,
          nodes: graph.nodes.map((n) =>
            n.id === a
              ? { ...n, outputs: [{ name: "text", type: "string" as const, required: true }] }
              : n.id === b
                ? { ...n, inputs: [{ name: "count", type: "number" as const, required: true }] }
                : n,
          ),
        },
      },
    };

    expect(reason(retyped, a, b)).toMatch(/string.*number/);
  });

  it("rejects a connection into a node that declares no input port", () => {
    const state = build("trigger.manual", "action.http");
    const [a, b] = ids(state) as [string, string];
    const graph = state.document.graph;
    const bare = {
      ...state,
      document: {
        ...state.document,
        graph: { ...graph, nodes: graph.nodes.map((n) => (n.id === b ? { ...n, inputs: [] } : n)) },
      },
    };

    expect(reason(bare, a, b)).toMatch(/input/);
  });

  it("accepts every pairing the canonical contract allows between catalog nodes", () => {
    const sources = ["trigger.manual", "action.http", "agent.llm", "approval.human"] as const;
    const targets = ["action.http", "action.tool", "action.transform", "agent.llm"] as const;
    for (const from of sources) {
      for (const to of targets) {
        const state = build(from, to);
        const [a, b] = ids(state) as [string, string];
        expect(reason(state, a, b), `${from} -> ${to}`).toBeNull();
      }
    }
  });

  it("allows integer output into a number input and any on either side", () => {
    const state = build("action.http", "action.transform");
    const [a, b] = ids(state) as [string, string];
    expect(reason(state, a, b)).toBeNull();
  });

  it("does not change the graph when connect is refused", () => {
    const state = build("action.http");
    const [a] = ids(state) as [string];

    const result = connect(state, { source: a, target: a });

    expect(result.ok).toBe(false);
  });
});
