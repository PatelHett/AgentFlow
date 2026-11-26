import type { WorkflowGraph } from "@agentflow/workflow-schema";

import {
  buildNode,
  configFieldsFor,
  type NodeType,
  type Position,
  type WorkflowNode,
} from "./catalog";
import { checkConnection, type ConnectionRequest } from "./connections";
import { computeLayout } from "./layout";

/**
 * Editor state is two separate trees:
 *  - `document`: the canonical ADR-005 graph (what is saved) plus its undo history;
 *  - `view`: visual and transient state (viewport, selection) that is never serialized, never
 *    undone and never counts as an unsaved change.
 * Node positions live in the document because the schema stores them in `metadata.position`.
 */
export interface DocumentState {
  graph: WorkflowGraph;
  /** The graph as last saved or loaded, to detect unsaved changes. */
  savedGraph: WorkflowGraph;
  past: WorkflowGraph[];
  future: WorkflowGraph[];
  /** Graph at the start of an in-progress drag, so the whole drag is one undo step. */
  dragBase: WorkflowGraph | null;
}

export interface Viewport {
  x: number;
  y: number;
  zoom: number;
}

export interface ViewState {
  viewport: Viewport;
  selectedNodeId: string | null;
  selectedEdgeId: string | null;
}

export interface EditorState {
  document: DocumentState;
  view: ViewState;
}

export function createEditorState(graph: WorkflowGraph): EditorState {
  return {
    document: { graph, savedGraph: graph, past: [], future: [], dragBase: null },
    view: { viewport: { x: 0, y: 0, zoom: 1 }, selectedNodeId: null, selectedEdgeId: null },
  };
}

const HISTORY_LIMIT = 100;

/** Applies a canonical change and records it for undo. */
function commit(state: EditorState, graph: WorkflowGraph): EditorState {
  const { document } = state;
  return {
    ...state,
    document: {
      ...document,
      graph,
      past: [...document.past, document.graph].slice(-HISTORY_LIMIT),
      future: [],
    },
  };
}

function uniqueId(prefix: string, taken: Set<string>): string {
  for (let n = 1; ; n += 1) {
    const id = `${prefix}_${String(n)}`;
    if (!taken.has(id)) return id;
  }
}

function mapNode(
  state: EditorState,
  id: string,
  change: (node: WorkflowNode) => WorkflowNode,
): EditorState {
  const { graph } = state.document;
  if (!graph.nodes.some((n) => n.id === id)) return state;
  return commit(state, {
    ...graph,
    nodes: graph.nodes.map((n) => (n.id === id ? change(n) : n)),
  });
}

export function addNode(state: EditorState, type: NodeType, position: Position): EditorState {
  const { graph } = state.document;
  const prefix = type === "agent.run" ? "agent" : (type.split(".")[1] ?? type);
  const id = uniqueId(prefix, new Set(graph.nodes.map((n) => n.id)));
  const next = commit(state, { ...graph, nodes: [...graph.nodes, buildNode(type, id, position)] });
  return { ...next, view: { ...next.view, selectedNodeId: id, selectedEdgeId: null } };
}

/** Adds an already built node (a Preset) and selects it. */
export function addBuiltNode(
  state: EditorState,
  build: (id: string) => WorkflowNode,
  prefix: string,
): EditorState {
  const { graph } = state.document;
  const id = uniqueId(prefix, new Set(graph.nodes.map((n) => n.id)));
  const next = commit(state, { ...graph, nodes: [...graph.nodes, build(id)] });
  return { ...next, view: { ...next.view, selectedNodeId: id, selectedEdgeId: null } };
}

/**
 * One-click upgrade of the deprecated `agent.llm` node (ADR-019): the node becomes an `agent.run`
 * that runs `agentVersionId` (the Agent the caller created from the inline prompt). Id, position,
 * label and connections are kept, so downstream References keep working. The old node received the
 * trigger input and the upstream data implicitly; the new one gets the trigger output as `input`.
 * It is an ordinary, undoable edit: saving it creates a new Workflow Version and leaves the old
 * one untouched.
 */
export function upgradeLlmNode(
  state: EditorState,
  nodeId: string,
  agentVersionId: string,
): EditorState {
  const { graph } = state.document;
  const old = graph.nodes.find((n) => n.id === nodeId);
  if (old?.type !== "agent.llm") return state;
  const upgraded = {
    ...buildNode("agent.run", old.id, old.metadata.position),
    metadata: old.metadata,
    execution: old.execution,
    config: { agent_version_id: agentVersionId, inputs: { input: "{{ payload }}" } },
  } as WorkflowNode;
  return commit(state, {
    ...graph,
    nodes: graph.nodes.map((n) => (n.id === nodeId ? upgraded : n)),
  });
}

export function removeNodes(state: EditorState, ids: string[]): EditorState {
  const gone = new Set(ids);
  const { graph } = state.document;
  const next = commit(state, {
    ...graph,
    nodes: graph.nodes.filter((n) => !gone.has(n.id)),
    edges: (graph.edges ?? []).filter((e) => !gone.has(e.source) && !gone.has(e.target)),
  });
  const selected = state.view.selectedNodeId;
  return {
    ...next,
    view: { ...next.view, selectedNodeId: selected && gone.has(selected) ? null : selected },
  };
}

export type ConnectResult = { ok: true; state: EditorState } | { ok: false; reason: string };

export function connect(state: EditorState, request: ConnectionRequest): ConnectResult {
  const { graph } = state.document;
  const reason = checkConnection(graph, request);
  if (reason) return { ok: false, reason };
  const edges = graph.edges ?? [];
  const id = uniqueId("edge", new Set(edges.map((e) => e.id)));
  const edge = {
    id,
    source: request.source,
    target: request.target,
    source_handle: request.sourceHandle ?? null,
  };
  return { ok: true, state: commit(state, { ...graph, edges: [...edges, edge] }) };
}

export function removeEdges(state: EditorState, ids: string[]): EditorState {
  const gone = new Set(ids);
  const { graph } = state.document;
  const next = commit(state, {
    ...graph,
    edges: (graph.edges ?? []).filter((e) => !gone.has(e.id)),
  });
  const selected = state.view.selectedEdgeId;
  return {
    ...next,
    view: { ...next.view, selectedEdgeId: selected && gone.has(selected) ? null : selected },
  };
}

/** Merges config values into a node. Cleared optional fields are removed from the config. */
export function updateNodeConfig(
  state: EditorState,
  id: string,
  patch: Record<string, unknown>,
): EditorState {
  return mapNode(state, id, (node) => {
    const optional = new Set(
      configFieldsFor(node.type)
        .filter((f) => !f.required)
        .map((f) => f.key),
    );
    const merged: Record<string, unknown> = { ...node.config, ...patch };
    const config = Object.fromEntries(
      Object.entries(merged).filter(([key, value]) => !(value === "" && optional.has(key))),
    );
    return { ...node, config } as WorkflowNode;
  });
}

export function renameNode(state: EditorState, id: string, label: string): EditorState {
  return mapNode(state, id, (node) => ({ ...node, metadata: { ...node.metadata, label } }));
}

/** Replaces all node positions at once (auto-layout): one undo step. */
export function setPositions(state: EditorState, positions: Record<string, Position>): EditorState {
  const { graph } = state.document;
  return commit(state, {
    ...graph,
    nodes: graph.nodes.map((n) => {
      const position = positions[n.id];
      return position ? { ...n, metadata: { ...n.metadata, position } } : n;
    }),
  });
}

export function autoLayout(state: EditorState): EditorState {
  return setPositions(state, computeLayout(state.document.graph));
}

/** Live position update while dragging: no history entry until `commitMove`. */
export function previewMove(state: EditorState, positions: Record<string, Position>): EditorState {
  const { document } = state;
  const graph: WorkflowGraph = {
    ...document.graph,
    nodes: document.graph.nodes.map((n) => {
      const position = positions[n.id];
      return position ? { ...n, metadata: { ...n.metadata, position } } : n;
    }),
  };
  return {
    ...state,
    document: { ...document, graph, dragBase: document.dragBase ?? document.graph },
  };
}

export function commitMove(state: EditorState): EditorState {
  const { document } = state;
  const base = document.dragBase;
  if (!base) return state;
  const moved = !deepEqual(base, document.graph);
  return {
    ...state,
    document: {
      ...document,
      dragBase: null,
      past: moved ? [...document.past, base].slice(-HISTORY_LIMIT) : document.past,
      future: moved ? [] : document.future,
    },
  };
}

export const canUndo = (state: EditorState): boolean => state.document.past.length > 0;
export const canRedo = (state: EditorState): boolean => state.document.future.length > 0;

export function undo(state: EditorState): EditorState {
  const { document } = state;
  const previous = document.past.at(-1);
  if (!previous) return state;
  return {
    ...state,
    document: {
      ...document,
      graph: previous,
      past: document.past.slice(0, -1),
      future: [document.graph, ...document.future],
    },
    view: keepSelectionIfPresent(state.view, previous),
  };
}

export function redo(state: EditorState): EditorState {
  const { document } = state;
  const [next, ...rest] = document.future;
  if (!next) return state;
  return {
    ...state,
    document: { ...document, graph: next, past: [...document.past, document.graph], future: rest },
    view: keepSelectionIfPresent(state.view, next),
  };
}

function keepSelectionIfPresent(view: ViewState, graph: WorkflowGraph): ViewState {
  const selected = view.selectedNodeId;
  const edge = view.selectedEdgeId;
  return {
    ...view,
    selectedNodeId: selected && graph.nodes.some((n) => n.id === selected) ? selected : null,
    selectedEdgeId: edge && (graph.edges ?? []).some((e) => e.id === edge) ? edge : null,
  };
}

export function isDirty(state: EditorState): boolean {
  return !deepEqual(state.document.graph, state.document.savedGraph);
}

/** Records `snapshot` (the graph that was actually sent) as saved; later edits stay dirty. */
export function markSaved(state: EditorState, snapshot: WorkflowGraph): EditorState {
  return { ...state, document: { ...state.document, savedGraph: snapshot } };
}

/** Replaces the document with a loaded or saved graph and resets history. */
export function loadGraph(state: EditorState, graph: WorkflowGraph): EditorState {
  return {
    ...createEditorState(graph),
    view: { ...state.view, selectedNodeId: null, selectedEdgeId: null },
  };
}

export function selectNode(state: EditorState, id: string | null): EditorState {
  return { ...state, view: { ...state.view, selectedNodeId: id, selectedEdgeId: null } };
}

export function selectEdge(state: EditorState, id: string | null): EditorState {
  return { ...state, view: { ...state.view, selectedEdgeId: id, selectedNodeId: null } };
}

export function setViewport(state: EditorState, viewport: Viewport): EditorState {
  return { ...state, view: { ...state.view, viewport } };
}

function deepEqual(a: unknown, b: unknown): boolean {
  if (a === b) return true;
  if (typeof a !== "object" || typeof b !== "object" || a === null || b === null) return false;
  const left = a as Record<string, unknown>;
  const right = b as Record<string, unknown>;
  const keys = Object.keys(left);
  if (Array.isArray(a) !== Array.isArray(b) || keys.length !== Object.keys(right).length) {
    return false;
  }
  return keys.every((key) => key in right && deepEqual(left[key], right[key]));
}
