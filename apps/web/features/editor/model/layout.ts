import dagre from "@dagrejs/dagre";
import type { WorkflowGraph } from "@agentflow/workflow-schema";

import type { Position } from "./catalog";

export const NODE_WIDTH = 220;
export const NODE_HEIGHT = 84;

/** Left-to-right layered layout (dagre). Returns top-left positions keyed by node id. */
export function computeLayout(graph: WorkflowGraph): Record<string, Position> {
  const g = new dagre.graphlib.Graph();
  g.setGraph({ rankdir: "LR", nodesep: 48, ranksep: 96 });
  g.setDefaultEdgeLabel(() => ({}));
  for (const node of graph.nodes) g.setNode(node.id, { width: NODE_WIDTH, height: NODE_HEIGHT });
  for (const edge of graph.edges ?? []) g.setEdge(edge.source, edge.target);
  dagre.layout(g);

  const positions: Record<string, Position> = {};
  for (const node of graph.nodes) {
    const laid = g.node(node.id) as { x: number; y: number };
    positions[node.id] = {
      x: Math.round(laid.x - NODE_WIDTH / 2),
      y: Math.round(laid.y - NODE_HEIGHT / 2),
    };
  }
  return positions;
}
