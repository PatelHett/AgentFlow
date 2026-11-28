import type { WorkflowGraph } from "@agentflow/workflow-schema";

import type { Position, WorkflowNode } from "../model/catalog";
import { computeLayout } from "../model/layout";

type LooseNode = Record<string, unknown> & {
  id?: unknown;
  metadata?: { label?: unknown; position?: unknown } & Record<string, unknown>;
};

const isPosition = (value: unknown): value is Position =>
  typeof value === "object" &&
  value !== null &&
  typeof (value as Position).x === "number" &&
  typeof (value as Position).y === "number";

/**
 * Turns a proposal's graph into a document the canvas can show. The proposal is applied as it is
 * (validation is shown on the proposal card, and again on Save); only the parts the canvas needs
 * to draw it are filled in: edges, labels and, when any node has no position, an auto-layout.
 */
export function prepareProposalGraph(proposed: unknown): WorkflowGraph {
  const source = (typeof proposed === "object" && proposed !== null ? proposed : {}) as {
    nodes?: unknown;
    edges?: unknown;
  };
  const rawNodes = Array.isArray(source.nodes) ? (source.nodes as LooseNode[]) : [];
  const edges = (Array.isArray(source.edges) ? source.edges : []) as NonNullable<
    WorkflowGraph["edges"]
  >;
  const nodes = rawNodes.map((node) => {
    const id = String(node.id);
    const metadata = node.metadata ?? {};
    return {
      ...node,
      id,
      metadata: {
        ...metadata,
        label: typeof metadata.label === "string" ? metadata.label : id,
        position: isPosition(metadata.position) ? metadata.position : { x: 0, y: 0 },
      },
    } as WorkflowNode;
  });
  const graph: WorkflowGraph = { schema_version: "1.0", nodes, edges };
  if (rawNodes.every((n) => isPosition(n.metadata?.position))) return graph;

  const positions = computeLayout(graph);
  return {
    ...graph,
    nodes: nodes.map((n) => {
      const position = positions[n.id];
      return position ? { ...n, metadata: { ...n.metadata, position } } : n;
    }),
  };
}
