"use client";

import type { WorkflowGraph } from "@agentflow/workflow-schema";
import {
  Background,
  Controls,
  Handle,
  Position,
  ReactFlow,
  ReactFlowProvider,
  useReactFlow,
  type Edge,
  type Node,
  type NodeProps,
} from "@xyflow/react";
import "@xyflow/react/dist/style.css";
import { useEffect, useMemo, type Ref } from "react";

import { specFor } from "@/features/editor/model/catalog";
import { computeLayout, NODE_HEIGHT, NODE_WIDTH } from "@/features/editor/model/layout";
import { useResolvedTheme } from "@/lib/useTheme";
import { cn } from "@/lib/utils";

import { escapeText } from "../model/payload";
import type { StepInfo, StepStatus } from "../model/schemas";

import { StatusLabel, statusLabel } from "./StatusLabel";

/** A node's state in one run: its latest Step's status, or not reached when it has no Step. */
export type NodeRunStatus = StepStatus | "NOT_REACHED";

/** Each top-level node's latest attempt. For-Each body Steps (with a parent) are not on the graph. */
function latestSteps(steps: readonly StepInfo[]): Map<string, StepInfo> {
  const latest = new Map<string, StepInfo>();
  for (const s of steps) {
    if (s.parent_step_id !== null) continue;
    const prev = latest.get(s.node_id);
    if (prev === undefined || s.attempt >= prev.attempt) latest.set(s.node_id, s);
  }
  return latest;
}

export function nodeRunStatus(
  definition: WorkflowGraph,
  steps: readonly StepInfo[],
): Map<string, NodeRunStatus> {
  const latest = latestSteps(steps);
  return new Map(
    definition.nodes.map((n) => [n.id, latest.get(n.id)?.status ?? "NOT_REACHED"] as const),
  );
}

const runLabel = (status: NodeRunStatus): string =>
  status === "NOT_REACHED" ? "Not reached" : statusLabel(status);

/** Border and tint per status. The status is also written out, so colour is never alone. */
const TONES: Record<NodeRunStatus, string> = {
  COMPLETED: "border-emerald-600 bg-emerald-50 dark:bg-emerald-950/40",
  FAILED: "border-red-600 bg-red-50 dark:bg-red-950/40",
  WAITING_APPROVAL: "border-amber-500 bg-amber-50 dark:bg-amber-950/40",
  RUNNING: "border-blue-600 bg-blue-50 dark:bg-blue-950/40",
  PENDING: "border-border bg-card",
  SKIPPED: "border-border border-dashed bg-muted/40",
  CANCELLED: "border-border bg-muted/40",
  UNKNOWN: "border-border bg-card",
  NOT_REACHED: "border-border border-dashed bg-muted/40 opacity-70",
};

const DOTS: Record<
  "COMPLETED" | "FAILED" | "WAITING_APPROVAL" | "RUNNING" | "NOT_REACHED",
  string
> = {
  COMPLETED: "bg-emerald-600",
  FAILED: "bg-red-600",
  WAITING_APPROVAL: "bg-amber-500",
  RUNNING: "bg-blue-600",
  NOT_REACHED: "bg-muted-foreground/40",
};

type RunNodeData = {
  label: string;
  typeLabel: string;
  status: NodeRunStatus;
  rawStatus: string;
  selected: boolean;
  onSelect: () => void;
};
type RunFlowNode = Node<RunNodeData, "run">;

function RunNodeView({ data }: NodeProps<RunFlowNode>) {
  const label = escapeText(data.label);
  return (
    <button
      type="button"
      aria-pressed={data.selected}
      aria-label={`${label}: ${runLabel(data.status)}`}
      data-status={data.status}
      onClick={data.onSelect}
      // The node wrapper is inert (nothing to drag or select); the button itself takes the click.
      style={{ pointerEvents: "auto" }}
      className={cn(
        "nodrag nopan block w-[220px] cursor-pointer rounded-md border-2 px-3 py-2 text-left shadow-sm outline-none",
        "focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2",
        TONES[data.status],
        data.selected && "ring-2 ring-ring ring-offset-2",
      )}
    >
      {/* Handles only anchor the edges; nothing on a run can be connected. */}
      <Handle type="target" position={Position.Left} isConnectable={false} className="opacity-0" />
      <span className="block truncate text-sm font-medium">{label}</span>
      <span className="block truncate text-xs text-muted-foreground">{data.typeLabel}</span>
      <span className="mt-1 block">
        {data.status === "NOT_REACHED" ? (
          <span className="text-xs font-medium text-muted-foreground">Not reached</span>
        ) : (
          <StatusLabel status={data.status} raw={data.rawStatus} />
        )}
      </span>
      <Handle type="source" position={Position.Right} isConnectable={false} className="opacity-0" />
    </button>
  );
}

const nodeTypes = { run: RunNodeView };

function typeLabel(type: WorkflowGraph["nodes"][number]["type"]): string {
  try {
    return specFor(type).label;
  } catch {
    return type;
  }
}

/** Stored positions, unless every node sits on the same spot (then the editor's auto layout). */
function positionsOf(definition: WorkflowGraph): Record<string, { x: number; y: number }> {
  const stored = definition.nodes.map((n) => n.metadata.position);
  const first = stored[0];
  const stacked =
    definition.nodes.length > 1 &&
    first !== undefined &&
    stored.every((p) => p.x === first.x && p.y === first.y);
  if (stacked) return computeLayout(definition);
  return Object.fromEntries(definition.nodes.map((n) => [n.id, n.metadata.position]));
}

export interface RunGraphProps {
  /** The definition of the version the run used. */
  definition: WorkflowGraph;
  steps: readonly StepInfo[];
  selectedNodeId: string | null;
  onSelectNode: (nodeId: string) => void;
  className?: string;
  /** The outer section, e.g. to scroll the graph into view. */
  ref?: Ref<HTMLElement>;
}

function Flow({ definition, steps, selectedNodeId, onSelectNode }: RunGraphProps) {
  const { setCenter, getZoom } = useReactFlow();
  const colorMode = useResolvedTheme();
  const positions = useMemo(() => positionsOf(definition), [definition]);
  const statuses = useMemo(() => nodeRunStatus(definition, steps), [definition, steps]);
  const raw = useMemo(
    () => new Map([...latestSteps(steps)].map(([id, s]) => [id, s.rawStatus] as const)),
    [steps],
  );

  const nodes = useMemo<RunFlowNode[]>(
    () =>
      definition.nodes.map((n) => ({
        id: n.id,
        type: "run",
        position: positions[n.id] ?? n.metadata.position,
        // Known size up front, so the drawing shows before (or without) measuring.
        initialWidth: NODE_WIDTH,
        initialHeight: NODE_HEIGHT,
        draggable: false,
        connectable: false,
        selectable: false,
        focusable: false,
        data: {
          label: n.metadata.label,
          typeLabel: typeLabel(n.type),
          status: statuses.get(n.id) ?? "NOT_REACHED",
          rawStatus: raw.get(n.id) ?? "",
          selected: n.id === selectedNodeId,
          onSelect: () => {
            onSelectNode(n.id);
          },
        },
      })),
    [definition.nodes, positions, statuses, raw, selectedNodeId, onSelectNode],
  );

  const edges = useMemo<Edge[]>(
    () =>
      (definition.edges ?? []).map((e) => {
        const from = statuses.get(e.source);
        const to = statuses.get(e.target);
        const travelled =
          from !== undefined && from !== "NOT_REACHED" && to !== undefined && to !== "NOT_REACHED";
        return {
          id: e.id,
          source: e.source,
          target: e.target,
          selectable: false,
          focusable: false,
          label: e.source_handle ?? undefined,
          animated: to === "RUNNING",
          style: travelled ? { strokeWidth: 2 } : { strokeDasharray: "4 4", opacity: 0.5 },
        };
      }),
    [definition.edges, statuses],
  );

  // Bring the selected node into the middle of the view (selection may come from the report).
  useEffect(() => {
    if (selectedNodeId === null) return;
    const p = positions[selectedNodeId];
    if (p === undefined) return;
    void setCenter(p.x + NODE_WIDTH / 2, p.y + NODE_HEIGHT / 2, {
      zoom: Math.max(getZoom(), 0.6),
      duration: 300,
    });
  }, [selectedNodeId, positions, setCenter, getZoom]);

  return (
    <ReactFlow<RunFlowNode>
      aria-label="Run graph canvas"
      forceColorMode={colorMode}
      nodes={nodes}
      edges={edges}
      nodeTypes={nodeTypes}
      nodesDraggable={false}
      nodesConnectable={false}
      nodesFocusable={false}
      edgesFocusable={false}
      elementsSelectable={false}
      deleteKeyCode={null}
      fitView
      fitViewOptions={{ padding: 0.2, maxZoom: 1 }}
      minZoom={0.2}
      maxZoom={2}
      proOptions={{ hideAttribution: true }}
    >
      <Background gap={20} />
      <Controls showInteractive={false} />
    </ReactFlow>
  );
}

function Legend() {
  const items = ["COMPLETED", "FAILED", "WAITING_APPROVAL", "RUNNING", "NOT_REACHED"] as const;
  return (
    <ul
      aria-label="Status legend"
      className="flex flex-wrap gap-x-4 gap-y-1 text-xs text-muted-foreground"
    >
      {items.map((s) => (
        <li key={s} className="inline-flex items-center gap-1.5">
          <span aria-hidden="true" className={cn("h-2.5 w-2.5 rounded-full", DOTS[s])} />
          <span>{runLabel(s)}</span>
        </li>
      ))}
    </ul>
  );
}

/** A read-only drawing of a workflow with each node coloured by its status in one run. */
export function RunGraph({ ref, ...props }: RunGraphProps) {
  return (
    <section ref={ref} aria-label="Run graph" className={cn("space-y-2", props.className)}>
      <div className="h-[22rem] overflow-hidden rounded-lg border bg-card shadow-sm">
        <ReactFlowProvider>
          <Flow {...props} />
        </ReactFlowProvider>
      </div>
      <Legend />
    </section>
  );
}

/** Node id to its name, for titling a run's step cards. */
export function nodeLabels(graph: WorkflowGraph): Record<string, string> {
  return Object.fromEntries(graph.nodes.map((n) => [n.id, n.metadata.label]));
}
