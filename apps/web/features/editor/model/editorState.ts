import type { WorkflowGraph } from "@agentflow/workflow-schema";

import {
  branchCases,
  buildNode,
  configFieldsFor,
  type BranchCase,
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
  return upgradeLlmNodes(state, { [nodeId]: agentVersionId });
}

/** The deprecated `agent.llm` nodes of a graph (they cannot sit in a For-Each body). */
export function legacyLlmNodes(
  graph: WorkflowGraph,
): Extract<WorkflowNode, { type: "agent.llm" }>[] {
  return graph.nodes.filter(
    (n): n is Extract<WorkflowNode, { type: "agent.llm" }> => n.type === "agent.llm",
  );
}

/**
 * Bulk upgrade: every `agent.llm` node named in `agentVersions` (node id -> the Agent Version
 * created from its prompt) becomes an `agent.run`, exactly as `upgradeLlmNode` does, in ONE undo
 * step. Nodes without an entry, or that are no longer `agent.llm`, are left alone.
 */
export function upgradeLlmNodes(
  state: EditorState,
  agentVersions: Readonly<Record<string, string>>,
): EditorState {
  const { graph } = state.document;
  const nodes = graph.nodes.map((old) => {
    const agentVersionId = agentVersions[old.id];
    if (old.type !== "agent.llm" || agentVersionId === undefined) return old;
    return {
      ...buildNode("agent.run", old.id, old.metadata.position),
      metadata: old.metadata,
      execution: old.execution,
      config: { agent_version_id: agentVersionId, inputs: { input: "{{ payload }}" } },
    } as WorkflowNode;
  });
  const changed = nodes.some((n, i) => n !== graph.nodes[i]);
  return changed ? commit(state, { ...graph, nodes }) : state;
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

/**
 * Replaces the whole graph as one undoable edit (the AI assistant's Apply to canvas, ADR-034).
 * Unlike `loadGraph` it keeps the history and the saved graph, so the change is unsaved until Save.
 */
export function replaceDocument(state: EditorState, graph: WorkflowGraph): EditorState {
  const next = commit(state, graph);
  return { ...next, view: keepSelectionIfPresent(next.view, graph) };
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

// --- ADR-024: Branch cases, Join edges and For-Each bodies ------------------------------------

type Edge = NonNullable<WorkflowGraph["edges"]>[number];

function setEdges(state: EditorState, change: (edges: Edge[]) => Edge[]): EditorState {
  const { graph } = state.document;
  return commit(state, { ...graph, edges: change(graph.edges ?? []) });
}

function withBranchCases(
  state: EditorState,
  id: string,
  change: (cases: BranchCase[]) => BranchCase[],
  remap: (edge: Edge) => Edge | null = (edge) => edge,
): EditorState {
  const node = state.document.graph.nodes.find((n) => n.id === id);
  const cases = node?.type === "condition.branch" ? branchCases(node.config) : null;
  if (node === undefined || cases === null) return state;
  const next = commit(state, {
    ...state.document.graph,
    nodes: state.document.graph.nodes.map((n) =>
      n.id === id ? ({ ...n, config: { cases: change(cases) } } as WorkflowNode) : n,
    ),
    edges: (state.document.graph.edges ?? []).flatMap((e) => {
      if (e.source !== id) return [e];
      const mapped = remap(e);
      return mapped === null ? [] : [mapped];
    }),
  });
  return next;
}

/** Two-way Branch -> cases: `true` stays the first case, the `false` edges move to `else`. */
export function convertBranchToCases(state: EditorState, id: string): EditorState {
  const node = state.document.graph.nodes.find((n) => n.id === id);
  if (node?.type !== "condition.branch" || branchCases(node.config) !== null) return state;
  const expression = (node.config as { expression?: string }).expression ?? "";
  const { graph } = state.document;
  return commit(state, {
    ...graph,
    nodes: graph.nodes.map((n) =>
      n.id === id
        ? ({ ...n, config: { cases: [{ name: "true", expression }] } } as WorkflowNode)
        : n,
    ),
    edges: (graph.edges ?? []).map((e) =>
      e.source === id && e.source_handle === "false" ? { ...e, source_handle: "else" } : e,
    ),
  });
}

export function addBranchCase(state: EditorState, id: string): EditorState {
  return withBranchCases(state, id, (cases) => {
    const taken = new Set(cases.map((c) => c.name));
    let n = cases.length + 1;
    while (taken.has(`case_${String(n)}`)) n += 1;
    return [...cases, { name: `case_${String(n)}`, expression: "" }];
  });
}

export function removeBranchCase(state: EditorState, id: string, index: number): EditorState {
  const node = state.document.graph.nodes.find((n) => n.id === id);
  const gone = branchCases(node?.config)?.[index]?.name;
  if (gone === undefined) return state;
  return withBranchCases(
    state,
    id,
    (cases) => cases.filter((_, i) => i !== index),
    (edge) => (edge.source_handle === gone ? null : edge),
  );
}

export function renameBranchCase(
  state: EditorState,
  id: string,
  index: number,
  name: string,
): EditorState {
  const node = state.document.graph.nodes.find((n) => n.id === id);
  const old = branchCases(node?.config)?.[index]?.name;
  if (old === undefined || old === name) return state;
  return withBranchCases(
    state,
    id,
    (cases) => cases.map((c, i) => (i === index ? { ...c, name } : c)),
    (edge) => (edge.source_handle === old ? { ...edge, source_handle: name } : edge),
  );
}

export function setBranchCaseExpression(
  state: EditorState,
  id: string,
  index: number,
  expression: string,
): EditorState {
  return withBranchCases(state, id, (cases) =>
    cases.map((c, i) => (i === index ? { ...c, expression } : c)),
  );
}

/** Cases are evaluated top to bottom: moving a case changes which one wins. */
export function moveBranchCase(
  state: EditorState,
  id: string,
  index: number,
  delta: -1 | 1,
): EditorState {
  return withBranchCases(state, id, (cases) => {
    const target = index + delta;
    if (target < 0 || target >= cases.length) return cases;
    const next = [...cases];
    const moved = next[index];
    const other = next[target];
    if (moved === undefined || other === undefined) return cases;
    next[index] = other;
    next[target] = moved;
    return next;
  });
}

/** Marks an edge into a Join as optional (a failed or skipped optional path does not fail it). */
export function setEdgeOptional(
  state: EditorState,
  edgeId: string,
  optional: boolean,
): EditorState {
  return setEdges(state, (edges) =>
    edges.map((e) => {
      if (e.id !== edgeId) return e;
      const rest = { ...e };
      delete rest.optional;
      return optional ? { ...rest, optional: true } : rest;
    }),
  );
}

type ForEachNode = Extract<WorkflowNode, { type: "control.for_each" }>;
type Body = ForEachNode["config"]["body"];
export const MAX_BODY_NODES = 20;

/** Types that may sit in a For-Each body: no triggers and no output node (ADR-024). */
export function bodyNodeTypes(): NodeType[] {
  return NODE_BODY_TYPES;
}
const NODE_BODY_TYPES: NodeType[] = [
  "action.transform",
  "action.tool",
  "action.http",
  "agent.run",
  "condition.branch",
  "approval.human",
  "control.join",
  "control.for_each",
];

/** The body as the editor shows it: an ordered chain, or null when it is a general sub-graph. */
export function chainOrder(body: Body): string[] | null {
  const nodes = body.nodes;
  const edges = body.edges ?? [];
  if (nodes.length === 0) return [];
  if (edges.length !== nodes.length - 1) return null;
  const next = new Map(edges.map((e) => [e.source, e.target]));
  const targets = new Set(edges.map((e) => e.target));
  const start = nodes.find((n) => !targets.has(n.id));
  if (start === undefined || next.size !== edges.length) return null;
  const order = [start.id];
  for (let id = next.get(start.id); id !== undefined; id = next.get(id)) order.push(id);
  return order.length === nodes.length ? order : null;
}

function chainEdges(forEachId: string, ids: string[]): Edge[] {
  return ids.slice(1).map((target, i) => ({
    id: `${forEachId}_e${String(i + 1)}`,
    source: ids[i] ?? "",
    target,
    source_handle: null,
  }));
}

function allNodeIds(nodes: WorkflowNode[]): Set<string> {
  const ids = new Set<string>();
  for (const n of nodes) {
    ids.add(n.id);
    if (n.type === "control.for_each")
      for (const inner of allNodeIds(n.config.body.nodes)) ids.add(inner);
  }
  return ids;
}

function withBody(state: EditorState, id: string, change: (body: Body) => Body): EditorState {
  return mapNode(state, id, (node) =>
    node.type === "control.for_each"
      ? { ...node, config: { ...node.config, body: change(node.config.body) } }
      : node,
  );
}

/** Appends a node to the end of the body chain (the body keeps one entry and one exit). */
export function addBodyNode(state: EditorState, forEachId: string, type: NodeType): EditorState {
  const taken = allNodeIds(state.document.graph.nodes);
  const prefix = `${forEachId}_${type === "agent.run" ? "agent" : (type.split(".")[1] ?? type)}`;
  return withBody(state, forEachId, (body) => {
    const order = chainOrder(body);
    if (order === null || body.nodes.length >= MAX_BODY_NODES) return body;
    let n = 1;
    while (taken.has(`${prefix}_${String(n)}`)) n += 1;
    const id = `${prefix}_${String(n)}`;
    const node = buildNode(type, id, { x: 0, y: 0 });
    return {
      nodes: [...body.nodes, node] as Body["nodes"],
      edges: chainEdges(forEachId, [...order, id]),
    };
  });
}

export function removeBodyNode(state: EditorState, forEachId: string, bodyId: string): EditorState {
  return withBody(state, forEachId, (body) => {
    const order = chainOrder(body);
    if (order === null) return body;
    const rest = order.filter((i) => i !== bodyId);
    return { nodes: body.nodes.filter((n) => n.id !== bodyId), edges: chainEdges(forEachId, rest) };
  });
}

export function moveBodyNode(
  state: EditorState,
  forEachId: string,
  bodyId: string,
  delta: -1 | 1,
): EditorState {
  return withBody(state, forEachId, (body) => {
    const order = chainOrder(body);
    if (order === null) return body;
    const from = order.indexOf(bodyId);
    const to = from + delta;
    if (from < 0 || to < 0 || to >= order.length) return body;
    const next = [...order];
    const a = next[from];
    const b = next[to];
    if (a === undefined || b === undefined) return body;
    next[from] = b;
    next[to] = a;
    return { nodes: body.nodes, edges: chainEdges(forEachId, next) };
  });
}

export function updateBodyNodeConfig(
  state: EditorState,
  forEachId: string,
  bodyId: string,
  patch: Record<string, unknown>,
): EditorState {
  return withBody(state, forEachId, (body) => ({
    ...body,
    nodes: body.nodes.map((n) =>
      n.id === bodyId ? ({ ...n, config: { ...n.config, ...patch } } as typeof n) : n,
    ),
  }));
}

/** Replaces the whole body (the JSON editor for a body that is not a simple chain). */
export function setForEachBody(state: EditorState, forEachId: string, body: Body): EditorState {
  return withBody(state, forEachId, () => body);
}
