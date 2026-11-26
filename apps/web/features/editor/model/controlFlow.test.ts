import { validateWorkflowGraph } from "@agentflow/workflow-schema";
import { describe, expect, it } from "vitest";

import { NODE_SPECS, sourceHandles } from "./catalog";
import { checkConnection } from "./connections";
import {
  addBodyNode,
  addBranchCase,
  addNode,
  bodyNodeTypes,
  chainOrder,
  connect,
  convertBranchToCases,
  createEditorState,
  moveBodyNode,
  moveBranchCase,
  removeBodyNode,
  removeBranchCase,
  renameBranchCase,
  setBranchCaseExpression,
  setEdgeOptional,
  updateBodyNodeConfig,
  type EditorState,
} from "./editorState";

const empty = () => createEditorState({ schema_version: "1.0", nodes: [], edges: [] });

function branchWithTwoWayEdges(): { state: EditorState; branch: string } {
  let state = addNode(empty(), "condition.branch", { x: 0, y: 0 });
  state = addNode(state, "action.transform", { x: 200, y: 0 });
  state = addNode(state, "action.transform", { x: 200, y: 100 });
  const [branch, a, b] = state.document.graph.nodes.map((n) => n.id) as [string, string, string];
  const first = connect(state, { source: branch, target: a, sourceHandle: "true" });
  if (!first.ok) throw new Error(first.reason);
  const second = connect(first.state, { source: branch, target: b, sourceHandle: "false" });
  if (!second.ok) throw new Error(second.reason);
  return { state: second.state, branch };
}

const handles = (state: EditorState) =>
  (state.document.graph.edges ?? []).map((e) => e.source_handle);

describe("palette", () => {
  it("offers Join and For-Each", () => {
    const types = NODE_SPECS.map((s) => s.type);
    expect(types).toContain("control.join");
    expect(types).toContain("control.for_each");
  });

  it("builds the ADR-024 defaults", () => {
    let state = addNode(empty(), "control.join", { x: 0, y: 0 });
    state = addNode(state, "control.for_each", { x: 0, y: 0 });

    const [join, loop] = state.document.graph.nodes;
    expect(join?.config).toEqual({ policy: "all" });
    expect(loop?.config).toMatchObject({
      max_items: 20,
      concurrency: 1,
      on_item_failure: "fail_fast",
    });
  });
});

describe("branch cases", () => {
  it("offers case names plus else as handles, or true and false for the two-way form", () => {
    expect(sourceHandles("condition.branch", { expression: "x" })).toEqual(["true", "false"]);
    expect(
      sourceHandles("condition.branch", { cases: [{ name: "big", expression: "x" }] }),
    ).toEqual(["big", "else"]);
  });

  it("converts the two-way form: true stays, false becomes else", () => {
    const { state, branch } = branchWithTwoWayEdges();

    const converted = convertBranchToCases(state, branch);

    expect(handles(converted)).toEqual(["true", "else"]);
    expect(converted.document.graph.nodes[0]?.config).toMatchObject({
      cases: [{ name: "true" }],
    });
  });

  it("renames a case with its edges, removes a case with its edges and keeps else", () => {
    const { state, branch } = branchWithTwoWayEdges();
    let next = convertBranchToCases(state, branch);

    next = renameBranchCase(next, branch, 0, "big");
    expect(handles(next)).toEqual(["big", "else"]);

    next = removeBranchCase(next, branch, 0);
    expect(handles(next)).toEqual(["else"]);
  });

  it("adds, reorders and edits cases (first true case wins, so order matters)", () => {
    const { state, branch } = branchWithTwoWayEdges();
    let next = convertBranchToCases(state, branch);
    next = addBranchCase(next, branch);
    next = setBranchCaseExpression(next, branch, 1, "input.n > 1");
    next = moveBranchCase(next, branch, 1, -1);

    expect(next.document.graph.nodes[0]?.config).toEqual({
      cases: [
        { name: "case_2", expression: "input.n > 1" },
        { name: "true", expression: "" },
      ],
    });
  });

  it("refuses a connection from a handle the Branch does not have", () => {
    const { state, branch } = branchWithTwoWayEdges();
    const converted = convertBranchToCases(state, branch);
    const target = converted.document.graph.nodes[1]?.id ?? "";

    expect(
      checkConnection(converted.document.graph, { source: branch, target, sourceHandle: "false" }),
    ).toMatch(/case handles or else/);
  });
});

describe("join edges", () => {
  it("marks an incoming edge optional and back", () => {
    const { state } = branchWithTwoWayEdges();
    const edge = state.document.graph.edges?.[0]?.id ?? "";

    const optional = setEdgeOptional(state, edge, true);
    expect(optional.document.graph.edges?.[0]).toMatchObject({ optional: true });

    const required = setEdgeOptional(optional, edge, false);
    expect(required.document.graph.edges?.[0]).not.toHaveProperty("optional");
  });
});

describe("for-each body", () => {
  function loop(): { state: EditorState; id: string } {
    const state = addNode(empty(), "control.for_each", { x: 0, y: 0 });
    return { state, id: state.document.graph.nodes[0]?.id ?? "" };
  }

  function body(state: EditorState) {
    const node = state.document.graph.nodes[0];
    if (node?.type !== "control.for_each") throw new Error("not a for-each");
    return node.config.body;
  }

  it("builds the body as a chain with one entry and one exit and unique ids", () => {
    const started = loop();
    const id = started.id;
    let state = started.state;
    state = addBodyNode(state, id, "action.transform");
    state = addBodyNode(state, id, "action.transform");
    state = addBodyNode(state, id, "action.tool");

    const ids = body(state).nodes.map((n) => n.id);
    expect(new Set(ids).size).toBe(3);
    expect(chainOrder(body(state))).toEqual(ids);
    expect(body(state).edges).toHaveLength(2);
  });

  it("offers no trigger or output node for a body", () => {
    expect(bodyNodeTypes().some((t) => t.startsWith("trigger.") || t === "output")).toBe(false);
  });

  it("stops at 20 body nodes", () => {
    const started = loop();
    const id = started.id;
    let state = started.state;
    for (let i = 0; i < 25; i += 1) state = addBodyNode(state, id, "action.transform");

    expect(body(state).nodes).toHaveLength(20);
  });

  it("removes and reorders body nodes, keeping the chain connected", () => {
    const started = loop();
    const id = started.id;
    let state = started.state;
    state = addBodyNode(state, id, "action.transform");
    state = addBodyNode(state, id, "action.transform");
    state = addBodyNode(state, id, "action.transform");
    const [first, second, third] = body(state).nodes.map((n) => n.id) as [string, string, string];

    state = moveBodyNode(state, id, third, -1);
    expect(chainOrder(body(state))).toEqual([first, third, second]);

    state = removeBodyNode(state, id, third);
    expect(chainOrder(body(state))).toEqual([first, second]);
  });

  it("produces a graph the schema accepts", () => {
    const started = loop();
    const id = started.id;
    let state = started.state;
    state = addBodyNode(state, id, "action.transform");
    state = updateBodyNodeConfig(state, id, `${id}_transform_1`, { expression: "item" });
    const graph = {
      ...state.document.graph,
      nodes: state.document.graph.nodes.map((n) =>
        n.type === "control.for_each"
          ? { ...n, config: { ...n.config, items: "{{ payload.items }}" } }
          : n,
      ),
    };

    const result = validateWorkflowGraph(JSON.parse(JSON.stringify(graph)));
    expect(result.ok ? [] : result.errors).toEqual([]);
  });
});
