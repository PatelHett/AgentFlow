import type { WorkflowGraph } from "@agentflow/workflow-schema";

/**
 * What changed between two saved Workflow Versions, for the Versions tab. Everything here is
 * plain text: config values are written by people and by the AI assistant, so they are never
 * rendered as markup. Node positions and edge ids are ignored: moving a node or re-drawing the
 * same connection is not a change worth reading.
 */
export interface NodeRef {
  id: string;
  label: string;
  type: string;
}

export interface FieldChange {
  /** "label", a config path ("url", "headers.x-a", "body.nodes[inner].config.expression"), or
   * "execution.<setting>". */
  field: string;
  before: string;
  after: string;
}

export interface NodeChange extends NodeRef {
  changes: FieldChange[];
}

export interface EdgeRef {
  from: string;
  to: string;
  handle: string | null;
}

export interface GraphDiff {
  addedNodes: NodeRef[];
  removedNodes: NodeRef[];
  changedNodes: NodeChange[];
  addedEdges: EdgeRef[];
  removedEdges: EdgeRef[];
}

const MAX_VALUE_CHARS = 200;
export const NOT_SET = "(not set)";

type Node = WorkflowGraph["nodes"][number];
type Edge = NonNullable<WorkflowGraph["edges"]>[number];

const ref = (node: Node): NodeRef => ({ id: node.id, label: node.metadata.label, type: node.type });

function text(value: unknown): string {
  if (value === undefined) return NOT_SET;
  const raw = typeof value === "string" ? value : JSON.stringify(value);
  return raw.length > MAX_VALUE_CHARS ? `${raw.slice(0, MAX_VALUE_CHARS)}…` : raw;
}

const isObject = (value: unknown): value is Record<string, unknown> =>
  typeof value === "object" && value !== null && !Array.isArray(value);

/** Arrays of objects that all carry an id (For-Each body nodes and edges) are keyed by id. */
function keyedById(value: unknown[]): Map<string, unknown> | null {
  if (!value.every((v) => isObject(v) && typeof v.id === "string")) return null;
  return new Map(value.map((v) => [(v as { id: string }).id, v]));
}

/** Leaf values by path; objects and id-keyed arrays are walked, other arrays are one value. */
function flatten(value: unknown, path: string, out: Map<string, unknown>): void {
  if (isObject(value)) {
    const entries = Object.entries(value);
    if (entries.length === 0 && path) out.set(path, value);
    for (const [key, inner] of entries) flatten(inner, path ? `${path}.${key}` : key, out);
    return;
  }
  if (Array.isArray(value) && value.length > 0) {
    const byId = keyedById(value);
    if (byId) {
      for (const [id, inner] of byId) flatten(withoutPosition(inner), `${path}[${id}]`, out);
      return;
    }
  }
  out.set(path, value);
}

/** Body nodes carry positions too; like top-level ones they are not a change. */
function withoutPosition(value: unknown): unknown {
  if (!isObject(value) || !isObject(value.metadata)) return value;
  const metadata = { ...value.metadata };
  delete metadata.position;
  return { ...value, metadata };
}

function fieldChanges(before: unknown, after: unknown, prefix: string): FieldChange[] {
  const left = new Map<string, unknown>();
  const right = new Map<string, unknown>();
  flatten(before, "", left);
  flatten(after, "", right);
  const fields = [...new Set([...left.keys(), ...right.keys()])].sort();
  return fields.flatMap((field) => {
    const a = text(left.get(field));
    const b = text(right.get(field));
    return a === b ? [] : [{ field: prefix + field, before: a, after: b }];
  });
}

function nodeChanges(before: Node, after: Node): FieldChange[] {
  const changes: FieldChange[] = [];
  if (before.metadata.label !== after.metadata.label) {
    changes.push({ field: "label", before: before.metadata.label, after: after.metadata.label });
  }
  if (before.type !== after.type) {
    changes.push({ field: "type", before: before.type, after: after.type });
  }
  changes.push(...fieldChanges(before.config, after.config, ""));
  changes.push(...fieldChanges(before.execution ?? {}, after.execution ?? {}, "execution."));
  return changes;
}

const edgeKey = (e: Edge) => `${e.source}\u0000${e.target}\u0000${e.source_handle ?? ""}`;

export function diffGraphs(before: WorkflowGraph, after: WorkflowGraph): GraphDiff {
  const old = new Map(before.nodes.map((n) => [n.id, n]));
  const now = new Map(after.nodes.map((n) => [n.id, n]));
  const label = (id: string) => now.get(id)?.metadata.label ?? old.get(id)?.metadata.label ?? id;
  const edgeRef = (e: Edge): EdgeRef => ({
    from: label(e.source),
    to: label(e.target),
    handle: e.source_handle ?? null,
  });

  const changedNodes: NodeChange[] = [];
  for (const node of after.nodes) {
    const previous = old.get(node.id);
    if (previous === undefined) continue;
    const changes = nodeChanges(previous, node);
    if (changes.length > 0) changedNodes.push({ ...ref(node), changes });
  }
  const oldEdges = new Map((before.edges ?? []).map((e) => [edgeKey(e), e]));
  const newEdges = new Map((after.edges ?? []).map((e) => [edgeKey(e), e]));
  return {
    addedNodes: after.nodes.filter((n) => !old.has(n.id)).map(ref),
    removedNodes: before.nodes.filter((n) => !now.has(n.id)).map(ref),
    changedNodes,
    addedEdges: [...newEdges].filter(([k]) => !oldEdges.has(k)).map(([, e]) => edgeRef(e)),
    removedEdges: [...oldEdges].filter(([k]) => !newEdges.has(k)).map(([, e]) => edgeRef(e)),
  };
}

export function isEmptyDiff(diff: GraphDiff): boolean {
  return (
    diff.addedNodes.length +
      diff.removedNodes.length +
      diff.changedNodes.length +
      diff.addedEdges.length +
      diff.removedEdges.length ===
    0
  );
}

export function describeDiff(diff: GraphDiff): string {
  if (isEmptyDiff(diff)) return "No differences";
  const steps = diff.addedNodes.length;
  return (
    `${String(steps)} ${steps === 1 ? "step" : "steps"} added, ` +
    `${String(diff.removedNodes.length)} removed, ${String(diff.changedNodes.length)} changed; ` +
    `${String(diff.addedEdges.length)} ${diff.addedEdges.length === 1 ? "connection" : "connections"} added, ` +
    `${String(diff.removedEdges.length)} removed`
  );
}
