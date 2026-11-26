import { PORT_CONTRACTS, type PortField, type WorkflowGraph } from "@agentflow/workflow-schema";

export type WorkflowNode = WorkflowGraph["nodes"][number];
export type NodeType = WorkflowNode["type"];
export type NodeCategory = WorkflowNode["category"];
export type Position = WorkflowNode["metadata"]["position"];

/** Sidebar grouping. Independent of the schema category: approvals are "action" nodes there. */
export type PaletteGroup =
  "triggers" | "agents" | "actions" | "conditions" | "approvals" | "outputs";

export interface NodeSpec {
  type: NodeType;
  label: string;
  group: PaletteGroup;
  description: string;
}

export const PALETTE_GROUPS: { id: PaletteGroup; label: string }[] = [
  { id: "triggers", label: "Triggers" },
  { id: "agents", label: "AI Agents" },
  { id: "actions", label: "Actions" },
  { id: "conditions", label: "Conditions" },
  { id: "approvals", label: "Approvals" },
  { id: "outputs", label: "Outputs" },
];

export const NODE_SPECS: NodeSpec[] = [
  {
    type: "trigger.manual",
    label: "Manual trigger",
    group: "triggers",
    description: "Start the workflow by hand",
  },
  {
    type: "trigger.schedule",
    label: "Schedule trigger",
    group: "triggers",
    description: "Start the workflow on a cron schedule",
  },
  {
    type: "trigger.webhook",
    label: "Webhook trigger",
    group: "triggers",
    description: "Start the workflow when a signed request arrives",
  },
  {
    type: "agent.run",
    label: "Agent",
    group: "agents",
    description: "Run a published Agent Version",
  },
  {
    type: "agent.llm",
    label: "LLM agent (deprecated)",
    group: "agents",
    description: "Inline prompt; upgrade it to an Agent",
  },
  {
    type: "action.http",
    label: "HTTP request",
    group: "actions",
    description: "Call an HTTP endpoint",
  },
  {
    type: "action.tool",
    label: "Tool",
    group: "actions",
    description: "Run a registered tool (email search, summarize, ...)",
  },
  {
    type: "action.transform",
    label: "Transform",
    group: "actions",
    description: "Reshape data with an expression",
  },
  {
    type: "condition.branch",
    label: "Branch",
    group: "conditions",
    description: "Route on a true/false expression",
  },
  {
    type: "approval.human",
    label: "Human approval",
    group: "approvals",
    description: "Pause until a person approves",
  },
  {
    type: "output",
    label: "Output",
    group: "outputs",
    description: "Name the result of the execution",
  },
];

export function specFor(type: NodeType): NodeSpec {
  const spec = NODE_SPECS.find((s) => s.type === type);
  if (!spec) throw new Error(`unknown node type ${type}`);
  return spec;
}

/** Typed input/output contract of a node type (ADR-005 ports). */
export interface NodeContract {
  inputs: PortField[];
  outputs: PortField[];
}

/** The canonical contract, generated from `workflow_schema.ports` (shared with the generator). */
export function contractFor(type: NodeType): NodeContract {
  const { inputs, outputs } = PORT_CONTRACTS[type];
  return { inputs: inputs.map((p) => ({ ...p })), outputs: outputs.map((p) => ({ ...p })) };
}

/**
 * Outgoing handles of a node: conditions branch on `true` / `false`, an output node (ADR-019)
 * ends the workflow and has none, others have one output.
 */
export function sourceHandles(type: NodeType): (string | null)[] {
  if (type === "output") return [];
  return type === "condition.branch" ? ["true", "false"] : [null];
}

/** Whether the node type can receive edges (triggers start a workflow and take no input). */
export function acceptsInput(type: NodeType): boolean {
  return !type.startsWith("trigger.");
}

export type ConfigFieldKind = "text" | "textarea" | "select" | "json";

export interface ConfigField {
  key: string;
  label: string;
  kind: ConfigFieldKind;
  required: boolean;
  options?: string[];
  help?: string;
}

/** Form description of each node type's config, mirroring the ADR-005 config models. */
export function configFieldsFor(type: NodeType): ConfigField[] {
  switch (type) {
    case "trigger.manual":
      return [];
    case "trigger.webhook":
      return [];
    case "trigger.schedule":
      return [
        { key: "cron", label: "Cron expression", kind: "text", required: true, help: "5 fields" },
        { key: "timezone", label: "Timezone", kind: "text", required: false },
      ];
    case "action.http":
      return [
        {
          key: "method",
          label: "Method",
          kind: "select",
          required: true,
          options: ["GET", "POST", "PUT", "PATCH", "DELETE"],
        },
        { key: "url", label: "URL", kind: "text", required: true },
        { key: "connection_id", label: "Connection", kind: "text", required: false },
      ];
    case "action.tool":
      return [
        { key: "tool", label: "Tool", kind: "text", required: true, help: "e.g. email.search" },
        {
          key: "arguments",
          label: "Arguments (JSON)",
          kind: "json",
          required: false,
          help: 'What the tool receives, e.g. {"query": "top tech news today", "max_results": 5}',
        },
        { key: "connection_id", label: "Connection", kind: "text", required: false },
      ];
    case "action.transform":
      return [{ key: "expression", label: "Expression", kind: "textarea", required: true }];
    case "condition.branch":
      return [{ key: "expression", label: "Condition", kind: "textarea", required: true }];
    case "agent.llm":
      return [
        { key: "prompt", label: "Prompt", kind: "textarea", required: true },
        { key: "model", label: "Model", kind: "text", required: false },
        { key: "connection_id", label: "Connection", kind: "text", required: false },
      ];
    case "approval.human":
      return [{ key: "prompt", label: "Approval prompt", kind: "textarea", required: true }];
    case "agent.run":
      return [
        {
          key: "agent_version_id",
          label: "Agent Version",
          kind: "text",
          required: true,
          help: "The immutable Agent Version to run (never the live Agent)",
        },
        {
          key: "inputs",
          label: "Inputs (JSON)",
          kind: "json",
          required: false,
          help: 'What the agent receives, e.g. {"text": "{{ nodes.search.output.results }}"}',
        },
      ];
    case "output":
      return [];
  }
}

export function buildNode(type: NodeType, id: string, position: Position): WorkflowNode {
  const { inputs, outputs } = contractFor(type);
  const metadata = { label: specFor(type).label, description: null, position };
  const base = { id, inputs, outputs, metadata };
  switch (type) {
    case "trigger.manual":
      return { ...base, type, category: "trigger", config: {} };
    case "trigger.webhook":
      return { ...base, type, category: "trigger", config: {} };
    case "trigger.schedule":
      return { ...base, type, category: "trigger", config: { cron: "0 9 * * *", timezone: "UTC" } };
    case "action.http":
      return { ...base, type, category: "action", config: { method: "GET", url: "" } };
    case "action.tool":
      return { ...base, type, category: "action", config: { tool: "", arguments: {} } };
    case "action.transform":
      return { ...base, type, category: "action", config: { expression: "" } };
    case "condition.branch":
      return { ...base, type, category: "condition", config: { expression: "" } };
    case "agent.llm":
      return { ...base, type, category: "agent", config: { prompt: "" } };
    case "approval.human":
      return { ...base, type, category: "action", config: { prompt: "" } };
    case "agent.run":
      return { ...base, type, category: "agent", config: { agent_version_id: "", inputs: {} } };
    case "output":
      return { ...base, type, category: "output", config: {} };
  }
}
