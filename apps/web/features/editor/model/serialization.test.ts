import { readFileSync } from "node:fs";
import path from "node:path";

import { validateWorkflowGraph } from "@agentflow/workflow-schema";
import { describe, expect, it } from "vitest";

import {
  addNode,
  autoLayout,
  canUndo,
  connect,
  createEditorState,
  isDirty,
  setViewport,
  undo,
  updateNodeConfig,
  type EditorState,
} from "./editorState";
import { describeErrors, loadWorkflowGraph, serializeWorkflow } from "./serialization";

const FIXTURES = path.resolve(
  import.meta.dirname,
  "../../../../../packages/workflow-schema/fixtures",
);
const fixture = (name: string): unknown =>
  JSON.parse(readFileSync(path.join(FIXTURES, name), "utf8"));

const empty = (): EditorState => createEditorState({ schema_version: "1.0", nodes: [], edges: [] });

describe("serialization to the canonical schema", () => {
  it("serializes an edited workflow into a graph the ADR-005 validator accepts", () => {
    let state = addNode(empty(), "trigger.manual", { x: 0, y: 0 });
    state = addNode(state, "action.http", { x: 240, y: 0 });
    const [a, b] = state.document.graph.nodes.map((n) => n.id) as [string, string];
    const connected = connect(state, { source: a, target: b });
    if (!connected.ok) throw new Error("setup failed");
    state = updateNodeConfig(connected.state, b, { url: "https://example.com/api" });

    const result = serializeWorkflow(state);

    expect(result.ok).toBe(true);
    expect(validateWorkflowGraph(result.ok ? result.graph : null).ok).toBe(true);
  });

  it("reports schema violations instead of serializing an invalid graph", () => {
    const state = updateNodeConfig(
      addNode(empty(), "trigger.schedule", { x: 0, y: 0 }),
      "schedule_1",
      { cron: 42 },
    );

    expect(serializeWorkflow(state).ok).toBe(false);
  });

  it.each(["valid/linear.json", "valid/all-node-types.json"])(
    "loads %s and serializes it back unchanged",
    (name) => {
      const raw = fixture(name);
      const loaded = loadWorkflowGraph(raw);
      if (!loaded.ok) throw new Error(loaded.errors.join(", "));

      const result = serializeWorkflow(createEditorState(loaded.graph));

      expect(result.ok && result.graph).toEqual(raw);
    },
  );

  it("refuses to load a definition that does not match the schema", () => {
    expect(loadWorkflowGraph(fixture("invalid/structural/unknown-node-type.json")).ok).toBe(false);
    expect(loadWorkflowGraph({ name: "legacy", nodes: [{ id: "x" }] }).ok).toBe(false);
  });
});

describe("canonical state is separate from visual state", () => {
  it("keeps viewport and selection out of the serialized graph", () => {
    const state = setViewport(addNode(empty(), "trigger.manual", { x: 0, y: 0 }), {
      x: 40,
      y: -10,
      zoom: 2,
    });

    const result = serializeWorkflow(state);

    expect(result.ok && Object.keys(result.graph).sort()).toEqual([
      "edges",
      "nodes",
      "schema_version",
    ]);
    expect(JSON.stringify(result)).not.toContain("zoom");
    expect(JSON.stringify(result)).not.toContain("selected");
  });

  it("does not make the document dirty or add history when the viewport changes", () => {
    const state = setViewport(empty(), { x: 5, y: 5, zoom: 0.5 });

    expect(isDirty(state)).toBe(false);
    expect(canUndo(state)).toBe(false);
  });

  it("does not undo the viewport", () => {
    let state = addNode(empty(), "trigger.manual", { x: 0, y: 0 });
    state = setViewport(state, { x: 9, y: 9, zoom: 3 });

    state = undo(state);

    expect(state.view.viewport).toEqual({ x: 9, y: 9, zoom: 3 });
  });
});

describe("auto-layout", () => {
  it("lays a chain out left to right without overlap, as one undo step", () => {
    let state = addNode(empty(), "trigger.manual", { x: 0, y: 0 });
    state = addNode(state, "action.http", { x: 0, y: 0 });
    state = addNode(state, "action.transform", { x: 0, y: 0 });
    const ids = state.document.graph.nodes.map((n) => n.id) as [string, string, string];
    for (const [source, target] of [
      [ids[0], ids[1]],
      [ids[1], ids[2]],
    ] as const) {
      const result = connect(state, { source, target });
      if (!result.ok) throw new Error("setup failed");
      state = result.state;
    }

    const laid = autoLayout(state);

    const xs = laid.document.graph.nodes.map((n) => n.metadata.position.x);
    expect(xs[0]).toBeLessThan(xs[1] ?? 0);
    expect(xs[1]).toBeLessThan(xs[2] ?? 0);
    expect(undo(laid).document.graph.nodes.map((n) => n.metadata.position.x)).toEqual([0, 0, 0]);
  });
});

describe("describeErrors", () => {
  const nodes = [
    { id: "manual_1", metadata: { label: "Manual trigger" } },
    { id: "tool_1", metadata: { label: "Read mail" } },
  ];
  it("names the node and the field in plain words", () => {
    expect(describeErrors(['/nodes/1/config/tool must match pattern "^x$"'], nodes)).toEqual([
      '"Read mail" (tool_1): choose a tool.',
    ]);
    expect(describeErrors(["/nodes/1/config must have required property 'prompt'"], nodes)).toEqual(
      ['"Read mail" (tool_1): fill in "prompt".'],
    );
  });
  it("leaves graph-level errors alone", () => {
    expect(describeErrors(["graph contains a cycle"], nodes)).toEqual(["graph contains a cycle"]);
  });
});
