/**
 * Canonical workflow graph schema package (ADR-005).
 * Types are generated from schema/workflow.schema.json, which is generated from the Python models.
 */
export const WORKFLOW_SCHEMA_PACKAGE = "@agentflow/workflow-schema";
export type * from "./generated/workflow";
export { PORT_CONTRACTS } from "./generated/port-contracts";
export type { PortContract, PortContractField } from "./generated/port-contracts";
export { validateWorkflowGraph } from "./validate";
export type { ValidationResult } from "./validate";
