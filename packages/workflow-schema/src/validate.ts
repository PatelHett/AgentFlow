import { Ajv2020 } from "ajv/dist/2020.js";
import schema from "../schema/workflow.schema.json" with { type: "json" };
import type { ErrorObject } from "ajv";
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
    const errors = focusedErrors(input, validateShape.errors ?? []);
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

const NODE_PATH = /^\/nodes\/(\d+)(\/.*)?$/;
// `{type: "#/$defs/ToolActionNode"}` from the discriminator annotation Pydantic emits.
const BRANCH_OF_TYPE: Record<string, string> = (() => {
  const nodes = (
    schema as { $defs: { WorkflowGraph: { properties: { nodes: { items: unknown } } } } }
  ).$defs.WorkflowGraph.properties.nodes.items as {
    discriminator?: { mapping?: Record<string, string> };
  };
  return nodes.discriminator?.mapping ?? {};
})();

/**
 * A node is a `oneOf` of every node type, so Ajv reports a failure once per type (a Tool with an
 * empty tool name also "fails" the HTTP and Transform rules). Re-check each failing node against
 * only the schema of its own `type`, so the message names the real problem. A node whose type is
 * unknown keeps a single, plain message.
 */
function focusedErrors(input: unknown, raw: ErrorObject[]): string[] {
  const plain = (e: ErrorObject) => `${e.instancePath} ${e.message ?? ""}`;
  const nodes = (input as { nodes?: unknown }).nodes;
  if (!Array.isArray(nodes)) return raw.map(plain);
  const out: string[] = [];
  const handled = new Set<number>();
  for (const e of raw) {
    const match = NODE_PATH.exec(e.instancePath);
    if (!match) {
      out.push(plain(e));
      continue;
    }
    const index = Number(match[1]);
    if (handled.has(index)) continue;
    handled.add(index);
    const node = nodes[index] as { type?: unknown } | null;
    const ref = typeof node?.type === "string" ? BRANCH_OF_TYPE[node.type] : undefined;
    const check = ref === undefined ? undefined : ajv.getSchema(`${schema.$id}${ref}`);
    if (check === undefined) {
      out.push(`/nodes/${String(index)}/type must be one of the known node types`);
      continue;
    }
    if (check(node)) continue;
    for (const inner of check.errors ?? [])
      out.push(`/nodes/${String(index)}${inner.instancePath} ${inner.message ?? ""}`);
  }
  return out;
}
