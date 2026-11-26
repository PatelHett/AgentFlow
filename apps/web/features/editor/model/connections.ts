import type { DataType, WorkflowGraph } from "@agentflow/workflow-schema";

import { acceptsInput, branchCases, sourceHandles } from "./catalog";

export interface ConnectionRequest {
  source: string;
  target: string;
  sourceHandle?: string | null | undefined;
}

/** Same rule as the ADR-007 engine: equal types, `any` on either side, integer into number. */
export function typesCompatible(produced: DataType, expected: DataType): boolean {
  return (
    produced === expected ||
    produced === "any" ||
    expected === "any" ||
    (produced === "integer" && expected === "number")
  );
}

function reaches(graph: WorkflowGraph, from: string, to: string): boolean {
  const seen = new Set<string>();
  const stack = [from];
  for (let id = stack.pop(); id !== undefined; id = stack.pop()) {
    if (id === to) return true;
    if (seen.has(id)) continue;
    seen.add(id);
    for (const edge of graph.edges ?? []) if (edge.source === id) stack.push(edge.target);
  }
  return false;
}

/**
 * Validates a proposed edge against the node contracts. Returns a human-readable reason when the
 * connection is not allowed, or null when it is. The backend validates again (ADR-007).
 */
export function checkConnection(graph: WorkflowGraph, request: ConnectionRequest): string | null {
  const { source, target } = request;
  const handle = request.sourceHandle ?? null;
  const from = graph.nodes.find((n) => n.id === source);
  const to = graph.nodes.find((n) => n.id === target);
  if (!from || !to) return "Connection refers to an unknown node";
  if (source === target) return "A node cannot be connected to itself";
  if (!acceptsInput(to.type)) return "A trigger starts a workflow and cannot receive a connection";

  if (from.type === "output")
    return "An output node ends the workflow and cannot be connected onward";

  const handles = sourceHandles(from.type, from.config);
  if (!handles.includes(handle)) {
    return from.type === "condition.branch"
      ? branchCases(from.config)
        ? "A Branch connects from one of its case handles or else"
        : "A condition connects from its true or false handle"
      : "This node has no output handle named " + String(handle);
  }
  if (
    (graph.edges ?? []).some(
      (e) => e.source === source && e.target === target && (e.source_handle ?? null) === handle,
    )
  ) {
    return "These nodes are already connected";
  }
  if (reaches(graph, target, source)) return "This connection would create a cycle";

  // Ports are paired by what is connected, not by name: the source's output feeds the target's
  // input. Every node type declares at most one of each (ADR-005 canonical contract).
  const produced = (from.outputs ?? [])[0];
  const expected = (to.inputs ?? [])[0];
  if (!produced) return "The source node declares no output port";
  if (!expected) return "The target node declares no input port";
  if (!typesCompatible(produced.type, expected.type)) {
    return `${produced.type} output "${produced.name}" cannot feed a ${expected.type} input "${expected.name}"`;
  }
  return null;
}
