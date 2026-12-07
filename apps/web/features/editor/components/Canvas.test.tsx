import { act, render } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { stubReactFlowDom } from "@/features/executions/components/reactFlowTestDom";

import { createEditorState } from "../model/editorState";
import { Canvas, toFlowNodes } from "./Canvas";

stubReactFlowDom();

afterEach(() => {
  document.documentElement.classList.remove("dark");
});

const renderCanvas = () =>
  render(
    <Canvas
      state={createEditorState({ schema_version: "1.0", nodes: [], edges: [] })}
      issueCounts={{}}
      onDropNode={vi.fn()}
      onConnect={vi.fn()}
      onPreviewMove={vi.fn()}
      onCommitMove={vi.fn()}
      onSelectNode={vi.fn()}
      onSelectEdge={vi.fn()}
      onViewportChange={vi.fn()}
    />,
  );

describe("Canvas colour mode", () => {
  it("draws the canvas light on a light page and dark on a dark page", async () => {
    const { container } = renderCanvas();
    const flow = () => container.querySelector(".react-flow");
    expect(flow()).toHaveClass("light");

    await act(async () => {
      document.documentElement.classList.add("dark");
      await Promise.resolve();
    });
    expect(flow()).toHaveClass("dark");
  });
});

describe("toFlowNodes (smooth dragging)", () => {
  const graph = createEditorState({
    schema_version: "1.0",
    nodes: [
      {
        id: "start",
        type: "trigger.manual",
        category: "trigger",
        config: {},
        inputs: [],
        outputs: [{ name: "payload", type: "object", required: true }],
        metadata: { label: "Start", description: null, position: { x: 10, y: 20 } },
      },
    ],
    edges: [],
  }).document.graph;

  it("keeps a node's measured size and drag state, so it never blinks out while moving", () => {
    const [node] = toFlowNodes(graph, {
      selectedNodeId: null,
      issueCounts: {},
      sizes: { start: { width: 240, height: 96 } },
      dragging: new Set(["start"]),
    });
    expect(node?.measured).toEqual({ width: 240, height: 96 });
    expect(node?.dragging).toBe(true);
    expect(node?.position).toEqual({ x: 10, y: 20 });
  });

  it("gives an unmeasured node a known starting size so it is drawn at once", () => {
    const [node] = toFlowNodes(graph, {
      selectedNodeId: "start",
      issueCounts: {},
      sizes: {},
      dragging: new Set(),
    });
    expect(node?.measured).toBeUndefined();
    expect(node?.initialWidth).toBeGreaterThan(0);
    expect(node?.initialHeight).toBeGreaterThan(0);
    expect(node?.dragging).toBe(false);
    expect(node?.selected).toBe(true);
  });
});
