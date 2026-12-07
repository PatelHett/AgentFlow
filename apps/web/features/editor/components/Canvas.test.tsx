import { act, render } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { stubReactFlowDom } from "@/features/executions/components/reactFlowTestDom";

import { createEditorState } from "../model/editorState";
import { Canvas } from "./Canvas";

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
