import {
  validateWorkflowGraph,
  type ValidationResult,
  type WorkflowGraph,
} from "@agentflow/workflow-schema";

import type { EditorState } from "./editorState";

/**
 * The canonical graph for saving. Only the `document` tree is read, so viewport and selection
 * can never leak into a saved version. The result is validated with the ADR-005 validator; the
 * backend validates again.
 */
export function serializeWorkflow(state: EditorState): ValidationResult {
  const { graph } = state.document;
  const canonical: WorkflowGraph = {
    schema_version: "1.0",
    nodes: graph.nodes,
    edges: graph.edges ?? [],
  };
  return validateWorkflowGraph(canonical);
}

/** Parses a stored definition. Anything that is not an ADR-005 graph is refused, not repaired. */
export function loadWorkflowGraph(definition: unknown): ValidationResult {
  return validateWorkflowGraph(definition);
}
