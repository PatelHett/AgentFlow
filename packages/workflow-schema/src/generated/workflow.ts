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
  | "INVALID_TOOL_SCHEMA"
  | "PRIVATE_DATA_REACHES_EGRESS"
  | "AGENT_PRIVATE_AND_EGRESS_TOOLS"
  | "UNKNOWN_REFERENCE_ROOT"
  | "REFERENCE_UNKNOWN_NODE"
  | "REFERENCE_UNKNOWN_PORT"
  | "REFERENCE_FORWARD"
  | "REFERENCE_NOT_PURE"
  | "REFERENCE_TOO_DEEP"
  | "REFERENCE_TYPE_MISMATCH"
  | "REFERENCE_LIMIT_EXCEEDED"
  | "ITEM_OUTSIDE_FOR_EACH"
  | "MULTIPLE_OUTPUT_NODES"
  | "OUTPUT_NODE_HAS_SUCCESSOR"
  | "OUTPUT_UNFED"
  | "UNKNOWN_AGENT_VERSION"
  | "AGENT_VERSION_NOT_VISIBLE"
  | "DEPRECATED_NODE"
  | "BRANCH_MISSING_ELSE"
  | "BRANCH_DUPLICATE_CASE"
  | "BRANCH_HANDLE_UNKNOWN"
  | "JOIN_WITHOUT_FANOUT"
  | "JOIN_TOO_FEW_INPUTS"
  | "JOIN_TOO_MANY_INPUTS"
  | "JOIN_INVALID_POLICY"
  | "JOIN_REQUIRED"
  | "FANOUT_TOO_WIDE"
  | "FOR_EACH_UNBOUNDED"
  | "FOR_EACH_CONCURRENCY_TOO_HIGH"
  | "FOR_EACH_BODY_INVALID"
  | "NESTING_TOO_DEEP"
  | "IMPLICIT_JOIN";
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
    | AgentRunNode
    | JoinNode
    | ForEachNode
    | OutputNode
  )[];
  schema_version?: "1.0";
}
/**
 * This interface was referenced by `WorkflowGraph`'s JSON-Schema
 * via the `definition` "WorkflowEdge".
 */
export interface WorkflowEdge {
  id: string;
  optional?: boolean;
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
 * No settings: the webhook itself (URL, secret, limits) is managed by the API (ADR-028).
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
 * Either the two-way form (``expression``: handles ``true``/``false``) or, ADR-024, ordered
 * ``cases`` evaluated top to bottom with a mandatory ``else`` edge.
 *
 * This interface was referenced by `WorkflowGraph`'s JSON-Schema
 * via the `definition` "BranchConditionConfig".
 */
export interface BranchConditionConfig {
  cases?:
    | [BranchCase]
    | [BranchCase, BranchCase]
    | [BranchCase, BranchCase, BranchCase]
    | [BranchCase, BranchCase, BranchCase, BranchCase]
    | [BranchCase, BranchCase, BranchCase, BranchCase, BranchCase]
    | [BranchCase, BranchCase, BranchCase, BranchCase, BranchCase, BranchCase]
    | [BranchCase, BranchCase, BranchCase, BranchCase, BranchCase, BranchCase, BranchCase]
    | [BranchCase, BranchCase, BranchCase, BranchCase, BranchCase, BranchCase, BranchCase, BranchCase]
    | [BranchCase, BranchCase, BranchCase, BranchCase, BranchCase, BranchCase, BranchCase, BranchCase, BranchCase]
    | [
        BranchCase,
        BranchCase,
        BranchCase,
        BranchCase,
        BranchCase,
        BranchCase,
        BranchCase,
        BranchCase,
        BranchCase,
        BranchCase
      ]
    | null;
  expression?: string | null;
}
/**
 * One case of a Branch (ADR-024): the edge handle is ``name``; ``else`` is reserved.
 *
 * This interface was referenced by `WorkflowGraph`'s JSON-Schema
 * via the `definition` "BranchCase".
 */
export interface BranchCase {
  expression: string;
  name: string;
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
 * via the `definition` "AgentRunNode".
 */
export interface AgentRunNode {
  category: "agent";
  config: AgentRunConfig;
  execution?: ExecutionConfig9;
  id: string;
  inputs?: PortField[];
  metadata: NodeMetadata;
  outputs?: PortField[];
  type: "agent.run";
}
/**
 * Run an immutable Agent Version (ADR-019, ADR-020), never the live Agent.
 *
 * ``inputs`` maps input names to literals or References (``{{ nodes.<id>.output.<port> }}``).
 * The Node holds no Tool list: the Agent Version decides. ``evaluator`` is defined by ADR-027.
 *
 * This interface was referenced by `WorkflowGraph`'s JSON-Schema
 * via the `definition` "AgentRunConfig".
 */
export interface AgentRunConfig {
  agent_version_id: string;
  evaluator?: {
    [k: string]: unknown;
  } | null;
  inputs?: {
    [k: string]: unknown;
  };
}
export interface ExecutionConfig9 {
  max_attempts?: number;
  retry_backoff_seconds?: number;
  timeout_seconds?: number | null;
}
/**
 * This interface was referenced by `WorkflowGraph`'s JSON-Schema
 * via the `definition` "JoinNode".
 */
export interface JoinNode {
  category: "control";
  config: JoinConfig;
  execution?: ExecutionConfig10;
  id: string;
  inputs?: PortField[];
  metadata: NodeMetadata;
  outputs?: PortField[];
  type: "control.join";
}
/**
 * ``all`` waits for every path, ``any`` for the first completed one, ``optional`` tolerates
 * failed or skipped paths on edges marked optional (ADR-024).
 *
 * This interface was referenced by `WorkflowGraph`'s JSON-Schema
 * via the `definition` "JoinConfig".
 */
export interface JoinConfig {
  policy?: "all" | "any" | "optional";
}
export interface ExecutionConfig10 {
  max_attempts?: number;
  retry_backoff_seconds?: number;
  timeout_seconds?: number | null;
}
/**
 * This interface was referenced by `WorkflowGraph`'s JSON-Schema
 * via the `definition` "ForEachNode".
 */
export interface ForEachNode {
  category: "control";
  config: ForEachConfig;
  execution?: ExecutionConfig12;
  id: string;
  inputs?: PortField[];
  metadata: NodeMetadata;
  outputs?: PortField[];
  type: "control.for_each";
}
/**
 * This interface was referenced by `WorkflowGraph`'s JSON-Schema
 * via the `definition` "ForEachConfig".
 */
export interface ForEachConfig {
  body: ForEachBody;
  concurrency?: number;
  items: string;
  max_items?: number;
  on_item_failure?: "fail_fast" | "continue";
}
/**
 * The fixed sub-graph of a For-Each (ADR-024): validated like a graph, stored in the Node.
 *
 * This interface was referenced by `WorkflowGraph`'s JSON-Schema
 * via the `definition` "ForEachBody".
 */
export interface ForEachBody {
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
    | AgentRunNode
    | JoinNode
    | ForEachNode
    | OutputNode
  )[];
}
/**
 * This interface was referenced by `WorkflowGraph`'s JSON-Schema
 * via the `definition` "OutputNode".
 */
export interface OutputNode {
  category: "output";
  config: OutputConfig;
  execution?: ExecutionConfig11;
  id: string;
  inputs?: PortField[];
  metadata: NodeMetadata;
  outputs?: PortField[];
  type: "output";
}
/**
 * The ``output`` node names the Execution result (ADR-019): it has no configuration.
 *
 * This interface was referenced by `WorkflowGraph`'s JSON-Schema
 * via the `definition` "OutputConfig".
 */
export interface OutputConfig {}
export interface ExecutionConfig11 {
  max_attempts?: number;
  retry_backoff_seconds?: number;
  timeout_seconds?: number | null;
}
export interface ExecutionConfig12 {
  max_attempts?: number;
  retry_backoff_seconds?: number;
  timeout_seconds?: number | null;
}
/**
 * This interface was referenced by `WorkflowGraph`'s JSON-Schema
 * via the `definition` "ExecutionConfig".
 */
export interface ExecutionConfig13 {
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
    | AgentRunNode
    | JoinNode
    | ForEachNode
    | OutputNode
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
