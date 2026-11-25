/**
 * Canonical workflow graph schema package (ADR-005).
 * Types are generated from schema/workflow.schema.json, which is generated from the Python models.
 */
export const WORKFLOW_SCHEMA_PACKAGE = "@agentflow/workflow-schema";
export type * from "./generated/workflow";
export { validateWorkflowGraph } from "./validate";
export type { ValidationResult } from "./validate";
