import { Ajv2020 } from "ajv/dist/2020.js";
import schema from "../schema/workflow.schema.json" with { type: "json" };
import type { WorkflowGraph } from "./generated/workflow";

export type ValidationResult = { ok: true; graph: WorkflowGraph } | { ok: false; errors: string[] };

const ajv = new Ajv2020();
// Pydantic annotates node unions with an OpenAPI `discriminator` (with a mapping, which Ajv does
// not implement). It is an annotation only: the `oneOf` branches already pin each `type` const.
ajv.addKeyword("discriminator");
const validateShape = ajv.compile<WorkflowGraph>(schema);

/**
 * Mirrors the Python models: JSON Schema conformance plus the graph rules JSON Schema cannot
 * express (unique ids, edge references, acyclicity).
 */
export function validateWorkflowGraph(input: unknown): ValidationResult {
  if (!validateShape(input)) {
    const errors = (validateShape.errors ?? []).map((e) => `${e.instancePath} ${e.message ?? ""}`);
    return { ok: false, errors };
  }
  const errors = graphRuleErrors(input);
  return errors.length > 0 ? { ok: false, errors } : { ok: true, graph: input };
}

function graphRuleErrors(graph: WorkflowGraph): string[] {
  const errors: string[] = [];
  const nodeIds = graph.nodes.map((n) => n.id);
  const known = new Set(nodeIds);
  if (known.size !== nodeIds.length) errors.push("duplicate node ids");
  const edges = graph.edges ?? [];
  if (new Set(edges.map((e) => e.id)).size !== edges.length) errors.push("duplicate edge ids");
  for (const edge of edges) {
    if (!known.has(edge.source) || !known.has(edge.target)) {
      errors.push(`edge ${edge.id} references an unknown node`);
    }
  }
  if (errors.length === 0 && hasCycle(nodeIds, edges)) {
    errors.push("graph contains a cycle (cycles are not supported in the MVP)");
  }
  return errors;
}

/** Kahn's algorithm: acyclic iff every node can be topologically removed. */
function hasCycle(nodeIds: string[], edges: { source: string; target: string }[]): boolean {
  const indegree = new Map(nodeIds.map((id) => [id, 0]));
  const successors = new Map<string, string[]>(nodeIds.map((id) => [id, []]));
  for (const { source, target } of edges) {
    indegree.set(target, (indegree.get(target) ?? 0) + 1);
    successors.get(source)?.push(target);
  }
  const ready = nodeIds.filter((id) => indegree.get(id) === 0);
  let removed = 0;
  for (let id = ready.pop(); id !== undefined; id = ready.pop()) {
    removed += 1;
    for (const next of successors.get(id) ?? []) {
      const degree = (indegree.get(next) ?? 0) - 1;
      indegree.set(next, degree);
      if (degree === 0) ready.push(next);
    }
  }
  return removed !== nodeIds.length;
}
