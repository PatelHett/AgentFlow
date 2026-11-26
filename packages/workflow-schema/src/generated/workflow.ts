/* GENERATED from schema/workflow.schema.json by scripts/generate-types.ts. Do not edit. */

/**
 * This interface was referenced by `WorkflowGraph`'s JSON-Schema
 * via the `definition` "DataType".
 */
export type DataType = "string" | "number" | "integer" | "boolean" | "object" | "array" | "any";
/**
 * This interface was referenced by `WorkflowGraph`'s JSON-Schema
 * via the `definition` "IssueCode".
 */
export type IssueCode =
  | "MISSING_TRIGGER"
  | "BROKEN_CONNECTION"
  | "UNREACHABLE_NODE"
  | "UNSUPPORTED_CYCLE"
  | "MISSING_REQUIRED_FIELD"
  | "INVALID_NODE_CONFIG"
  | "UNKNOWN_NODE_TYPE"
  | "INVALID_TRIGGER_CONFIG"
  | "INCOMPATIBLE_EDGE_TYPES"
  | "UNFED_INPUT"
  | "DUPLICATE_ID"
  | "INVALID_EDGE"
  | "MISSING_CREDENTIALS"
  | "MISSING_PERMISSION"
  | "UNKNOWN_TOOL"
  | "INVALID_TOOL_ARGUMENTS"
  | "MALFORMED_ENTRY"
  | "INVALID_TOOL_SCHEMA";
/**
 * This interface was referenced by `WorkflowGraph`'s JSON-Schema
 * via the `definition` "Severity".
 */
export type Severity = "error" | "warning";

export interface WorkflowGraph {
  edges?: WorkflowEdge[];
  nodes: (
    | ManualTriggerNode
    | ScheduleTriggerNode
    | WebhookTriggerNode
    | HttpActionNode
    | ToolActionNode
    | TransformActionNode
    | BranchConditionNode
    | LlmAgentNode
    | HumanApprovalNode
  )[];
  schema_version?: "1.0";
}
/**
 * This interface was referenced by `WorkflowGraph`'s JSON-Schema
 * via the `definition` "WorkflowEdge".
 */
export interface WorkflowEdge {
  id: string;
  source: string;
  source_handle?: string | null;
  target: string;
}
/**
 * This interface was referenced by `WorkflowGraph`'s JSON-Schema
 * via the `definition` "ManualTriggerNode".
 */
export interface ManualTriggerNode {
  category: "trigger";
  config: ManualTriggerConfig;
  execution?: ExecutionConfig;
  id: string;
  inputs?: PortField[];
  metadata: NodeMetadata;
  outputs?: PortField[];
  type: "trigger.manual";
}
/**
 * This interface was referenced by `WorkflowGraph`'s JSON-Schema
 * via the `definition` "ManualTriggerConfig".
 */
export interface ManualTriggerConfig {}
export interface ExecutionConfig {
  max_attempts?: number;
  retry_backoff_seconds?: number;
  timeout_seconds?: number | null;
}
/**
 * One typed field of a node's input or output contract.
 *
 * This interface was referenced by `WorkflowGraph`'s JSON-Schema
 * via the `definition` "PortField".
 */
export interface PortField {
  name: string;
  required?: boolean;
  type: DataType;
}
/**
 * This interface was referenced by `WorkflowGraph`'s JSON-Schema
 * via the `definition` "NodeMetadata".
 */
export interface NodeMetadata {
  description?: string | null;
  label: string;
  position: Position;
}
/**
 * This interface was referenced by `WorkflowGraph`'s JSON-Schema
 * via the `definition` "Position".
 */
export interface Position {
  x: number;
  y: number;
}
/**
 * This interface was referenced by `WorkflowGraph`'s JSON-Schema
 * via the `definition` "ScheduleTriggerNode".
 */
export interface ScheduleTriggerNode {
  category: "trigger";
  config: ScheduleTriggerConfig;
  execution?: ExecutionConfig1;
  id: string;
  inputs?: PortField[];
  metadata: NodeMetadata;
  outputs?: PortField[];
  type: "trigger.schedule";
}
/**
 * This interface was referenced by `WorkflowGraph`'s JSON-Schema
 * via the `definition` "ScheduleTriggerConfig".
 */
export interface ScheduleTriggerConfig {
  cron: string;
  timezone?: string;
}
export interface ExecutionConfig1 {
  max_attempts?: number;
  retry_backoff_seconds?: number;
  timeout_seconds?: number | null;
}
/**
 * This interface was referenced by `WorkflowGraph`'s JSON-Schema
 * via the `definition` "WebhookTriggerNode".
 */
export interface WebhookTriggerNode {
  category: "trigger";
  config: WebhookTriggerConfig;
  execution?: ExecutionConfig2;
  id: string;
  inputs?: PortField[];
  metadata: NodeMetadata;
  outputs?: PortField[];
  type: "trigger.webhook";
}
/**
 * No settings: the webhook itself (URL, secret, limits) is managed through the API (ADR-028).
 *
 * This interface was referenced by `WorkflowGraph`'s JSON-Schema
 * via the `definition` "WebhookTriggerConfig".
 */
export interface WebhookTriggerConfig {}
export interface ExecutionConfig2 {
  max_attempts?: number;
  retry_backoff_seconds?: number;
  timeout_seconds?: number | null;
}
/**
 * This interface was referenced by `WorkflowGraph`'s JSON-Schema
 * via the `definition` "HttpActionNode".
 */
export interface HttpActionNode {
  category: "action";
  config: HttpActionConfig;
  execution?: ExecutionConfig3;
  id: string;
  inputs?: PortField[];
  metadata: NodeMetadata;
  outputs?: PortField[];
  type: "action.http";
}
/**
 * This interface was referenced by `WorkflowGraph`'s JSON-Schema
 * via the `definition` "HttpActionConfig".
 */
export interface HttpActionConfig {
  connection_id?: string | null;
  method: "GET" | "POST" | "PUT" | "PATCH" | "DELETE";
  url: string;
}
export interface ExecutionConfig3 {
  max_attempts?: number;
  retry_backoff_seconds?: number;
  timeout_seconds?: number | null;
}
/**
 * This interface was referenced by `WorkflowGraph`'s JSON-Schema
 * via the `definition` "ToolActionNode".
 */
export interface ToolActionNode {
  category: "action";
  config: ToolActionConfig;
  execution?: ExecutionConfig4;
  id: string;
  inputs?: PortField[];
  metadata: NodeMetadata;
  outputs?: PortField[];
  type: "action.tool";
}
/**
 * Run a registered tool (ADR-012). A tool is code registered by the platform, never data.
 *
 * ``arguments`` maps argument names to literal values, or to ``{"expr": "<expression>"}`` which
 * the worker evaluates against the upstream data before the call.
 *
 * This interface was referenced by `WorkflowGraph`'s JSON-Schema
 * via the `definition` "ToolActionConfig".
 */
export interface ToolActionConfig {
  arguments?: {
    [k: string]: unknown;
  };
  connection_id?: string | null;
  tool: string;
}
export interface ExecutionConfig4 {
  max_attempts?: number;
  retry_backoff_seconds?: number;
  timeout_seconds?: number | null;
}
/**
 * This interface was referenced by `WorkflowGraph`'s JSON-Schema
 * via the `definition` "TransformActionNode".
 */
export interface TransformActionNode {
  category: "action";
  config: TransformActionConfig;
  execution?: ExecutionConfig5;
  id: string;
  inputs?: PortField[];
  metadata: NodeMetadata;
  outputs?: PortField[];
  type: "action.transform";
}
/**
 * This interface was referenced by `WorkflowGraph`'s JSON-Schema
 * via the `definition` "TransformActionConfig".
 */
export interface TransformActionConfig {
  expression: string;
}
export interface ExecutionConfig5 {
  max_attempts?: number;
  retry_backoff_seconds?: number;
  timeout_seconds?: number | null;
}
/**
 * This interface was referenced by `WorkflowGraph`'s JSON-Schema
 * via the `definition` "BranchConditionNode".
 */
export interface BranchConditionNode {
  category: "condition";
  config: BranchConditionConfig;
  execution?: ExecutionConfig6;
  id: string;
  inputs?: PortField[];
  metadata: NodeMetadata;
  outputs?: PortField[];
  type: "condition.branch";
}
/**
 * This interface was referenced by `WorkflowGraph`'s JSON-Schema
 * via the `definition` "BranchConditionConfig".
 */
export interface BranchConditionConfig {
  expression: string;
}
export interface ExecutionConfig6 {
  max_attempts?: number;
  retry_backoff_seconds?: number;
  timeout_seconds?: number | null;
}
/**
 * This interface was referenced by `WorkflowGraph`'s JSON-Schema
 * via the `definition` "LlmAgentNode".
 */
export interface LlmAgentNode {
  category: "agent";
  config: LlmAgentConfig;
  execution?: ExecutionConfig7;
  id: string;
  inputs?: PortField[];
  metadata: NodeMetadata;
  outputs?: PortField[];
  type: "agent.llm";
}
/**
 * This interface was referenced by `WorkflowGraph`'s JSON-Schema
 * via the `definition` "LlmAgentConfig".
 */
export interface LlmAgentConfig {
  connection_id?: string | null;
  model?: string | null;
  prompt: string;
}
export interface ExecutionConfig7 {
  max_attempts?: number;
  retry_backoff_seconds?: number;
  timeout_seconds?: number | null;
}
/**
 * Human approval gate. Categorised as an action: it performs a side effect (a request).
 *
 * This interface was referenced by `WorkflowGraph`'s JSON-Schema
 * via the `definition` "HumanApprovalNode".
 */
export interface HumanApprovalNode {
  category: "action";
  config: HumanApprovalConfig;
  execution?: ExecutionConfig8;
  id: string;
  inputs?: PortField[];
  metadata: NodeMetadata;
  outputs?: PortField[];
  type: "approval.human";
}
/**
 * This interface was referenced by `WorkflowGraph`'s JSON-Schema
 * via the `definition` "HumanApprovalConfig".
 */
export interface HumanApprovalConfig {
  prompt: string;
}
export interface ExecutionConfig8 {
  max_attempts?: number;
  retry_backoff_seconds?: number;
  timeout_seconds?: number | null;
}
/**
 * This interface was referenced by `WorkflowGraph`'s JSON-Schema
 * via the `definition` "ExecutionConfig".
 */
export interface ExecutionConfig9 {
  max_attempts?: number;
  retry_backoff_seconds?: number;
  timeout_seconds?: number | null;
}
/**
 * This interface was referenced by `WorkflowGraph`'s JSON-Schema
 * via the `definition` "ValidationIssue".
 */
export interface ValidationIssue {
  code: IssueCode;
  edge_id?: string | null;
  message: string;
  node_id?: string | null;
  severity: Severity;
  suggested_resolution: string;
}
/**
 * This interface was referenced by `WorkflowGraph`'s JSON-Schema
 * via the `definition` "ValidationReport".
 */
export interface ValidationReport {
  error_count: number;
  issues: ValidationIssue[];
  valid: boolean;
  warning_count: number;
}
/**
 * This interface was referenced by `WorkflowGraph`'s JSON-Schema
 * via the `definition` "WorkflowGraph".
 */
export interface WorkflowGraph1 {
  edges?: WorkflowEdge[];
  nodes: (
    | ManualTriggerNode
    | ScheduleTriggerNode
    | WebhookTriggerNode
    | HttpActionNode
    | ToolActionNode
    | TransformActionNode
    | BranchConditionNode
    | LlmAgentNode
    | HumanApprovalNode
  )[];
  schema_version?: "1.0";
}
/**
 * Immutable snapshot of a workflow graph at a version number.
 *
 * This interface was referenced by `WorkflowGraph`'s JSON-Schema
 * via the `definition` "WorkflowVersion".
 */
export interface WorkflowVersion {
  created_at: string;
  graph: WorkflowGraph1;
  version: number;
  workflow_id: string;
}
