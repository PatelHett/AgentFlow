import { validateWorkflowGraph } from "@agentflow/workflow-schema";
import { describe, expect, it } from "vitest";

import { AGENT_PRESETS, buildPresetNode, presetsFromTools, type ToolDescriptor } from "./presets";

const tool = (over: Partial<ToolDescriptor> & { name: string }): ToolDescriptor => ({
  description: "A tool",
  enabled: true,
  requires_approval: false,
  idempotent: false,
  side_effects: "none",
  connection_kind: null,
  input_schema: { type: "object", properties: {} },
  output_schema: { type: "object", properties: {} },
  ...over,
});

const MAILBOX = tool({
  name: "mailbox.read",
  connection_kind: "mail",
  side_effects: "read",
  input_schema: {
    type: "object",
    properties: {
      limit: { type: "integer", minimum: 1, maximum: 50, default: 5 },
      unread_only: { type: "boolean", default: false },
    },
  },
  output_schema: {
    type: "object",
    properties: { messages: { type: "array" }, count: { type: "integer" } },
    required: ["messages", "count"],
  },
});

const graphWith = (node: unknown) => ({
  schema_version: "1.0",
  nodes: [node],
  edges: [],
});

describe("Presets derived from the tool catalogue", () => {
  it("offers a Preset for a tool the editor has never heard of", () => {
    const presets = presetsFromTools([
      tool({
        name: "demo.shout",
        output_schema: { type: "object", properties: { text: { type: "string" } } },
      }),
    ]);

    expect(presets).toHaveLength(1);
    expect(presets[0]).toMatchObject({ kind: "tool", tool: "demo.shout", label: "Demo shout" });
    expect(presets[0]?.outputs).toEqual([{ name: "text", type: "string", required: false }]);
  });

  it("uses the product names for the initial tools", () => {
    const labels = presetsFromTools([
      tool({ name: "web.search" }),
      tool({ name: "web.fetch" }),
      MAILBOX,
    ]).map((p) => p.label);

    expect(labels).toEqual(["Web Search", "Web Fetch", "Mailbox Reader"]);
  });

  it("builds a plain action.tool node with typed ports and the tool's defaults", () => {
    const [preset] = presetsFromTools([MAILBOX]);
    if (!preset) throw new Error("no preset");

    const node = buildPresetNode(preset, "mailbox_1", { x: 10, y: 20 });

    expect(node).toMatchObject({
      type: "action.tool",
      category: "action",
      config: { tool: "mailbox.read", arguments: { limit: 5, unread_only: true } },
      metadata: { label: "Mailbox Reader", position: { x: 10, y: 20 } },
    });
    expect(node.outputs).toEqual([
      { name: "messages", type: "array", required: true },
      { name: "count", type: "integer", required: true },
    ]);
    // a Preset is an editor convenience only: the saved graph is an ordinary tool node
    expect(validateWorkflowGraph(graphWith(node)).ok).toBe(true);
    expect(JSON.stringify(node)).not.toContain("preset");
  });

  it("builds the built-in Agent presets as agent.run nodes for a given Agent Version", () => {
    expect(AGENT_PRESETS.map((p) => p.label)).toEqual(["Summarizer", "Filter"]);
    const summarizer = AGENT_PRESETS[0];
    if (!summarizer) throw new Error("no preset");

    const node = buildPresetNode(summarizer, "summarizer_1", { x: 0, y: 0 }, "av-123");

    expect(node).toMatchObject({
      type: "agent.run",
      category: "agent",
      config: { agent_version_id: "av-123", inputs: { text: "" } },
    });
    expect(node.outputs).toEqual([{ name: "text", type: "string", required: true }]);
    expect(validateWorkflowGraph(graphWith(node)).ok).toBe(true);
  });

  it("refuses to build an Agent preset without an Agent Version", () => {
    const filter = AGENT_PRESETS[1];
    if (!filter) throw new Error("no preset");

    expect(() => buildPresetNode(filter, "f", { x: 0, y: 0 })).toThrow(/Agent Version/);
  });
});
