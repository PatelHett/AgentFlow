import type { WorkflowGraph } from "@agentflow/workflow-schema";
import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import { linearGraph, step } from "../model/fixtures";

import { RunGraph, nodeLabels, nodeRunStatus } from "./RunGraph";
import { stubReactFlowDom } from "./reactFlowTestDom";

stubReactFlowDom();

const node = (id: string, label: string, x: number, type = "action.http") =>
  ({
    id,
    type,
    category: type.startsWith("trigger") ? "trigger" : "action",
    inputs: [],
    outputs: [],
    metadata: { label, description: null, position: { x, y: 0 } },
    config: type.startsWith("trigger")
      ? {}
      : { method: "GET", url: "https://example.test", headers: {}, timeout_seconds: 10 },
  }) as unknown as WorkflowGraph["nodes"][number];

const definition: WorkflowGraph = {
  schema_version: "1.0",
  nodes: [
    node("start", "Start", 0, "trigger.manual"),
    node("fetch", "Fetch orders", 300),
    node("notify", "Notify team", 600),
  ],
  edges: [
    { id: "e1", source: "start", target: "fetch" },
    { id: "e2", source: "fetch", target: "notify" },
  ],
};

const steps = [
  step({ node_id: "start", status: "COMPLETED" }),
  step({ node_id: "fetch", status: "FAILED", attempt: 1 }),
  step({ node_id: "fetch", status: "COMPLETED", attempt: 2 }),
];

describe("nodeRunStatus", () => {
  it("takes each node's latest top-level attempt and marks nodes without a Step as not reached", () => {
    const statuses = nodeRunStatus(definition, [
      ...steps,
      step({ node_id: "notify", status: "FAILED", parent_step_id: "x" }),
    ]);
    expect(statuses.get("start")).toBe("COMPLETED");
    expect(statuses.get("fetch")).toBe("COMPLETED");
    expect(statuses.get("notify")).toBe("NOT_REACHED");
  });
});

describe("RunGraph", () => {
  it("draws every node as a button named by its label and its status, read-only", () => {
    render(
      <RunGraph
        definition={definition}
        steps={steps}
        selectedNodeId={null}
        onSelectNode={vi.fn()}
      />,
    );
    const graph = screen.getByRole("region", { name: "Run graph" });
    expect(within(graph).getByRole("button", { name: "Start: Completed" })).toBeInTheDocument();
    expect(within(graph).getByRole("button", { name: "Fetch orders: Completed" })).toHaveAttribute(
      "data-status",
      "COMPLETED",
    );
    expect(within(graph).getByRole("button", { name: "Notify team: Not reached" })).toHaveAttribute(
      "data-status",
      "NOT_REACHED",
    );
    // No connection handles: nothing can be wired up on a run.
    expect(graph.querySelector(".react-flow__handle.connectable")).toBeNull();
  });

  it("draws the graph in the page's theme", () => {
    document.documentElement.classList.add("dark");
    const { container } = render(
      <RunGraph
        definition={definition}
        steps={steps}
        selectedNodeId={null}
        onSelectNode={vi.fn()}
      />,
    );
    expect(container.querySelector(".react-flow")).toHaveClass("dark");
    document.documentElement.classList.remove("dark");
  });

  it("shows a status legend", () => {
    render(
      <RunGraph
        definition={definition}
        steps={steps}
        selectedNodeId={null}
        onSelectNode={vi.fn()}
      />,
    );
    const legend = screen.getByRole("list", { name: "Status legend" });
    for (const label of ["Completed", "Failed", "Waiting for approval", "Running", "Not reached"]) {
      expect(within(legend).getByText(label)).toBeInTheDocument();
    }
  });

  it("selects a node on click and on keyboard, and marks the selected one", async () => {
    const user = userEvent.setup();
    const onSelect = vi.fn();
    const { rerender } = render(
      <RunGraph
        definition={definition}
        steps={steps}
        selectedNodeId={null}
        onSelectNode={onSelect}
      />,
    );
    await user.click(screen.getByRole("button", { name: "Fetch orders: Completed" }));
    expect(onSelect).toHaveBeenCalledWith("fetch");

    screen.getByRole("button", { name: "Start: Completed" }).focus();
    await user.keyboard("{Enter}");
    expect(onSelect).toHaveBeenCalledWith("start");

    rerender(
      <RunGraph
        definition={definition}
        steps={steps}
        selectedNodeId="fetch"
        onSelectNode={onSelect}
      />,
    );
    expect(screen.getByRole("button", { name: "Fetch orders: Completed" })).toHaveAttribute(
      "aria-pressed",
      "true",
    );
    expect(screen.getByRole("button", { name: "Start: Completed" })).toHaveAttribute(
      "aria-pressed",
      "false",
    );
  });

  it("renders untrusted labels as text", () => {
    const hostile = {
      ...definition,
      nodes: [node("x", "<img src=x onerror=alert(1)>", 0)],
      edges: [],
    } as WorkflowGraph;
    render(
      <RunGraph definition={hostile} steps={[]} selectedNodeId={null} onSelectNode={vi.fn()} />,
    );
    expect(screen.getByText("<img src=x onerror=alert(1)>")).toBeInTheDocument();
    expect(document.querySelector("img")).toBeNull();
  });
});

describe("nodeLabels", () => {
  it("maps node ids to their names", () => {
    expect(nodeLabels(linearGraph(["a", "b"]))).toEqual({ a: "Node a", b: "Node b" });
  });
});
