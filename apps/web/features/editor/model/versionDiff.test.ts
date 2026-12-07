import type { WorkflowGraph } from "@agentflow/workflow-schema";
import { describe, expect, it } from "vitest";

import { buildNode, type NodeType, type WorkflowNode } from "./catalog";
import { describeDiff, diffGraphs, isEmptyDiff } from "./versionDiff";

function node(
  type: NodeType,
  id: string,
  config: Record<string, unknown> = {},
  label?: string,
): WorkflowNode {
  const built = buildNode(type, id, { x: 0, y: 0 });
  return {
    ...built,
    config: { ...built.config, ...config },
    metadata: { ...built.metadata, label: label ?? id },
  } as WorkflowNode;
}

const edge = (source: string, target: string, handle: string | null = null, id?: string) => ({
  id: id ?? `${source}-${target}`,
  source,
  target,
  source_handle: handle,
});

const graph = (nodes: WorkflowNode[], edges: ReturnType<typeof edge>[] = []): WorkflowGraph => ({
  schema_version: "1.0",
  nodes,
  edges,
});

describe("diffGraphs", () => {
  it("finds no change between identical graphs, ignoring positions and edge ids", () => {
    const a = graph(
      [node("trigger.manual", "start"), node("action.http", "call")],
      [edge("start", "call", null, "edge_1")],
    );
    const moved = graph(
      a.nodes.map((n) => ({ ...n, metadata: { ...n.metadata, position: { x: 99, y: 7 } } })),
      [edge("start", "call", null, "edge_9")],
    );

    const diff = diffGraphs(a, moved);

    expect(isEmptyDiff(diff)).toBe(true);
  });

  it("lists added and removed nodes with their label and type", () => {
    const before = graph([
      node("trigger.manual", "start", {}, "Start"),
      node("action.http", "old"),
    ]);
    const after = graph([
      node("trigger.manual", "start", {}, "Start"),
      node("action.transform", "shape", { expression: "payload" }, "Shape it"),
    ]);

    const diff = diffGraphs(before, after);

    expect(diff.addedNodes).toEqual([{ id: "shape", label: "Shape it", type: "action.transform" }]);
    expect(diff.removedNodes).toEqual([{ id: "old", label: "old", type: "action.http" }]);
    expect(diff.changedNodes).toEqual([]);
  });

  it("shows each changed config field as before and after, as plain text", () => {
    const before = graph([
      node("action.http", "call", { url: "https://a.example", method: "GET" }),
    ]);
    const after = graph([
      node(
        "action.http",
        "call",
        { url: "https://b.example", method: "GET", headers: { "x-a": "1" } },
        "Call B",
      ),
    ]);

    const [changed] = diffGraphs(before, after).changedNodes;

    expect(changed?.id).toBe("call");
    expect(changed?.label).toBe("Call B");
    expect(changed?.changes).toEqual(
      expect.arrayContaining([
        { field: "label", before: "call", after: "Call B" },
        { field: "url", before: "https://a.example", after: "https://b.example" },
        { field: "headers.x-a", before: "(not set)", after: "1" },
      ]),
    );
    expect(changed?.changes.some((c) => c.field === "method")).toBe(false);
  });

  it("keys For-Each body nodes by id so a body edit names the body node", () => {
    const body = (expression: string) => ({
      nodes: [node("action.transform", "inner", { expression })],
      edges: [],
    });
    const before = graph([
      node("control.for_each", "loop", { items: "{{ payload.items }}", body: body("item") }),
    ]);
    const after = graph([
      node("control.for_each", "loop", { items: "{{ payload.items }}", body: body("item.name") }),
    ]);

    const [changed] = diffGraphs(before, after).changedNodes;

    expect(changed?.changes).toEqual([
      { field: "body.nodes[inner].config.expression", before: "item", after: "item.name" },
    ]);
  });

  it("reports retry and timeout changes", () => {
    const execution = { timeout_seconds: null, max_attempts: 1, retry_backoff_seconds: 0 };
    const base = { ...node("action.http", "call"), execution } as WorkflowNode;
    const before = graph([base]);
    const after = graph([{ ...base, execution: { ...execution, max_attempts: 3 } }]);

    const [changed] = diffGraphs(before, after).changedNodes;

    expect(changed?.changes).toEqual([
      { field: "execution.max_attempts", before: "1", after: "3" },
    ]);
  });

  it("lists added and removed edges by node label and branch handle", () => {
    const nodes = [
      node("trigger.manual", "start", {}, "Start"),
      node("condition.branch", "check", { expression: "true" }, "Check"),
      node("action.http", "call", {}, "Call"),
    ];
    const before = graph(nodes, [edge("start", "check"), edge("check", "call", "true")]);
    const after = graph(nodes, [edge("start", "check"), edge("check", "call", "false")]);

    const diff = diffGraphs(before, after);

    expect(diff.addedEdges).toEqual([{ from: "Check", to: "Call", handle: "false" }]);
    expect(diff.removedEdges).toEqual([{ from: "Check", to: "Call", handle: "true" }]);
  });

  it("shortens very long values and never returns markup, only text", () => {
    const long = "<b>x</b>".repeat(100);
    const before = graph([node("action.transform", "t", { expression: "a" })]);
    const after = graph([node("action.transform", "t", { expression: long })]);

    const [change] = diffGraphs(before, after).changedNodes[0]?.changes ?? [];

    expect(change?.after.length).toBeLessThanOrEqual(201);
    expect(change?.after.endsWith("…")).toBe(true);
  });
});

describe("describeDiff", () => {
  it("summarises the counts in one line", () => {
    const before = graph([node("trigger.manual", "start"), node("action.http", "gone")]);
    const after = graph(
      [
        node("trigger.manual", "start", {}, "Begin"),
        node("action.transform", "new", { expression: "1" }),
      ],
      [edge("start", "new")],
    );

    expect(describeDiff(diffGraphs(before, after))).toBe(
      "1 step added, 1 removed, 1 changed; 1 connection added, 0 removed",
    );
    expect(describeDiff(diffGraphs(before, before))).toBe("No differences");
  });
});
