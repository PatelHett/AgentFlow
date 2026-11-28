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
  const result = validateWorkflowGraph(canonical);
  if (result.ok) return result;
  return { ok: false, errors: describeErrors(result.errors, canonical.nodes) };
}

/** The canvas in the canonical shape, unvalidated: AI aids (ADR-034) read half-built graphs too. */
export function canvasGraph(state: EditorState): WorkflowGraph {
  const { graph } = state.document;
  return { schema_version: "1.0", nodes: graph.nodes, edges: graph.edges ?? [] };
}

const NODE_ERROR = /^\/nodes\/(\d+)(?:\/config)?(?:\/([^\s/]+))? (.*)$/;

/** Turns a schema error into a sentence that names the node and the field to fix. */
export function describeErrors(
  errors: string[],
  nodes: readonly { id: string; metadata: { label: string } }[],
): string[] {
  return errors.map((error) => {
    const match = NODE_ERROR.exec(error);
    const node = match ? nodes[Number(match[1])] : undefined;
    if (!match || !node) return error;
    const who = `"${node.metadata.label}" (${node.id})`;
    const field = match[2];
    const rest = match[3] ?? "";
    const required = /must have required property '([^']+)'/.exec(rest);
    if (required) return `${who}: fill in "${required[1] ?? ""}".`;
    if (field === "tool") return `${who}: choose a tool.`;
    if (field && /pattern|fewer than|must be string/.test(rest)) {
      return `${who}: "${field}" is empty or not valid yet.`;
    }
    return `${who}: ${field ? `"${field}" ` : ""}${rest}.`;
  });
}

/** Parses a stored definition. Anything that is not an ADR-005 graph is refused, not repaired. */
export function loadWorkflowGraph(definition: unknown): ValidationResult {
  return validateWorkflowGraph(definition);
}
