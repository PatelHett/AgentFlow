import type { DataType, PortField } from "@agentflow/workflow-schema";

import { buildNode, contractFor, type Position, type WorkflowNode } from "./catalog";

/**
 * Palette Presets (ADR-019). A Preset is an editor-only template of a node: a Tool name plus
 * pre-filled, typed ports. It is NOT a node type and is never saved: the saved graph holds a plain
 * `action.tool` or `agent.run` node. Presets for tools are derived from the tool catalogue the API
 * serves, so a tool added to the registry shows up here with no editor or schema change.
 */

/** One entry of `GET /organizations/{id}/tools`. */
export interface ToolDescriptor {
  name: string;
  description: string;
  enabled: boolean;
  requires_approval: boolean;
  idempotent: boolean;
  side_effects: string;
  connection_kind: string | null;
  input_schema: Record<string, unknown>;
  output_schema: Record<string, unknown>;
}

export interface Preset {
  /** Stable key: the tool name, or `agent:<slug>` for a built-in Agent. */
  id: string;
  label: string;
  description: string;
  kind: "tool" | "agent";
  tool?: string;
  arguments: Record<string, unknown>;
  inputs: PortField[];
  outputs: PortField[];
}

const PRODUCT_NAMES: Record<string, string> = {
  "web.search": "Web Search",
  "web.fetch": "Web Fetch",
  "mailbox.read": "Mailbox Reader",
  "memory.read": "Memory: read",
  "memory.write": "Memory: write",
};

/** Arguments a Preset sets beyond the tool's own defaults (the Mailbox Reader reads unread mail). */
const PRESET_ARGUMENTS: Record<string, Record<string, unknown>> = {
  "mailbox.read": { limit: 5, unread_only: true },
};

const PORT_NAME = /^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$/;
const DATA_TYPES: readonly string[] = ["string", "number", "integer", "boolean", "object", "array"];

function titleOf(name: string): string {
  const words = name.replace(/[._]/g, " ");
  return words.charAt(0).toUpperCase() + words.slice(1);
}

function properties(schema: Record<string, unknown>): Record<string, Record<string, unknown>> {
  const raw = schema["properties"];
  return typeof raw === "object" && raw !== null
    ? (raw as Record<string, Record<string, unknown>>)
    : {};
}

/** Output ports of a tool: one per property of its output schema. */
function portsOf(schema: Record<string, unknown>): PortField[] {
  const required = new Set(
    Array.isArray(schema["required"]) ? (schema["required"] as string[]) : [],
  );
  return Object.entries(properties(schema))
    .filter(([name]) => PORT_NAME.test(name))
    .map(([name, definition]) => {
      const declared = definition["type"];
      const type = (
        typeof declared === "string" && DATA_TYPES.includes(declared) ? declared : "any"
      ) as DataType;
      return { name, type, required: required.has(name) };
    });
}

function defaultsOf(schema: Record<string, unknown>): Record<string, unknown> {
  const defaults: Record<string, unknown> = {};
  for (const [name, definition] of Object.entries(properties(schema))) {
    if ("default" in definition) defaults[name] = definition["default"];
  }
  return defaults;
}

export function presetsFromTools(tools: ToolDescriptor[]): Preset[] {
  return tools.map((tool) => ({
    id: tool.name,
    label: PRODUCT_NAMES[tool.name] ?? titleOf(tool.name),
    description: tool.description,
    kind: "tool",
    tool: tool.name,
    arguments: { ...defaultsOf(tool.input_schema), ...(PRESET_ARGUMENTS[tool.name] ?? {}) },
    inputs: contractFor("action.tool").inputs,
    outputs: portsOf(tool.output_schema),
  }));
}

const agentPort = (name: string, type: DataType): PortField => ({ name, type, required: true });

/**
 * Built-in Agent Presets. Their Agents are copied into the organization on first use (ADR-029
 * rules); the Agent Version id comes from that copy (ADR-020), so the editor can add them only
 * when it is given a way to obtain one.
 */
export const AGENT_PRESETS: Preset[] = [
  {
    id: "agent:summarizer",
    label: "Summarizer",
    description: "Text in, text out",
    kind: "agent",
    arguments: { text: "" },
    inputs: contractFor("agent.run").inputs,
    outputs: [agentPort("text", "string")],
  },
  {
    id: "agent:filter",
    label: "Filter",
    description: "List in, filtered list out",
    kind: "agent",
    arguments: { items: "" },
    inputs: contractFor("agent.run").inputs,
    outputs: [agentPort("items", "array")],
  },
];

export function buildPresetNode(
  preset: Preset,
  id: string,
  position: Position,
  agentVersionId?: string,
): WorkflowNode {
  if (preset.kind === "agent") {
    if (!agentVersionId) throw new Error("An Agent preset needs an Agent Version");
    const node = buildNode("agent.run", id, position);
    return {
      ...node,
      metadata: { ...node.metadata, label: preset.label },
      outputs: preset.outputs,
      config: { agent_version_id: agentVersionId, inputs: { ...preset.arguments } },
    } as WorkflowNode;
  }
  const node = buildNode("action.tool", id, position);
  return {
    ...node,
    metadata: { ...node.metadata, label: preset.label },
    inputs: preset.inputs,
    outputs: preset.outputs,
    config: { tool: preset.tool ?? "", arguments: { ...preset.arguments } },
  } as WorkflowNode;
}
