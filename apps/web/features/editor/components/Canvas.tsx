"use client";

import {
  Background,
  BackgroundVariant,
  Controls,
  MarkerType,
  MiniMap,
  ReactFlow,
  ReactFlowProvider,
  useReactFlow,
  type Edge,
  type NodeChangeset,
} from "@xyflow/react";
import "@xyflow/react/dist/style.css";
import { useEffect, useMemo, useRef, type DragEvent } from "react";

import { useResolvedTheme } from "@/lib/useTheme";

import { checkConnection } from "../model/connections";
import type { NodeType, Position } from "../model/catalog";
import type { EditorState, Viewport } from "../model/editorState";
import { EmptyCanvasGuide } from "./EmptyCanvasGuide";
import { DRAG_MIME } from "./NodePalette";
import { sectionFor } from "./nodeVisuals";
import { WorkflowNodeView, type WorkflowFlowNode } from "./WorkflowNodeView";

const nodeTypes = { workflow: WorkflowNodeView };

export interface CanvasProps {
  state: EditorState;
  /** Number of validation issues per node id, from the last validation run. */
  issueCounts: Record<string, number>;
  onDropNode: (type: NodeType, position: Position) => void;
  onConnect: (connection: {
    source: string;
    target: string;
    sourceHandle?: string | null | undefined;
  }) => void;
  onPreviewMove: (positions: Record<string, Position>) => void;
  onCommitMove: () => void;
  onSelectNode: (id: string | null) => void;
  onSelectEdge: (id: string | null) => void;
  onViewportChange: (viewport: Viewport) => void;
  /** Opens the AI assistant; offered on the empty canvas when given. */
  onOpenAssistant?: () => void;
  /** Pan to this node; a new `seq` repeats the pan for the same node (e.g. a validation issue). */
  focus?: { nodeId: string; seq: number } | null;
}

/** Approximate size of a node card, to centre a node added from the empty-canvas guide. */
const NODE_SIZE = { width: 240, height: 80 };

function Flow(props: CanvasProps) {
  const { state } = props;
  const { screenToFlowPosition, setCenter, getZoom, getNode } = useReactFlow();
  const colorMode = useResolvedTheme();
  const wrapper = useRef<HTMLDivElement>(null);
  const { graph } = state.document;

  // Only a new focus request pans (getNode reads the live position without re-running on moves).
  const focus = props.focus ?? null;
  useEffect(() => {
    if (focus === null) return;
    const node = getNode(focus.nodeId);
    if (!node) return;
    const { x, y } = node.position;
    void setCenter(x + NODE_SIZE.width / 2, y + NODE_SIZE.height / 2, {
      zoom: Math.max(getZoom(), 1),
      duration: 300,
    });
  }, [focus, setCenter, getZoom, getNode]);
  const { selectedNodeId, selectedEdgeId } = state.view;

  const nodes = useMemo<WorkflowFlowNode[]>(
    () =>
      graph.nodes.map((node) => ({
        id: node.id,
        type: "workflow",
        position: node.metadata.position,
        selected: node.id === selectedNodeId,
        data: { node, issueCount: props.issueCounts[node.id] ?? 0 },
      })),
    [graph.nodes, selectedNodeId, props.issueCounts],
  );
  const edges = useMemo<Edge[]>(
    () =>
      (graph.edges ?? []).map((edge) => ({
        id: edge.id,
        source: edge.source,
        target: edge.target,
        sourceHandle: edge.source_handle ?? null,
        selected: edge.id === selectedEdgeId,
        markerEnd: { type: MarkerType.ArrowClosed, width: 16, height: 16 },
        labelBgPadding: [6, 3] as [number, number],
        labelBgBorderRadius: 4,
        label:
          edge.optional === true
            ? `${edge.source_handle ?? ""} (optional)`.trim()
            : (edge.source_handle ?? undefined),
      })),
    [graph.edges, selectedEdgeId],
  );

  const onNodesChange = (changes: NodeChangeset<WorkflowFlowNode>) => {
    const moves: Record<string, Position> = {};
    for (const change of changes.toArray()) {
      if (change.type === "position" && change.position) moves[change.id] = change.position;
      else if (change.type === "select" && change.selected) props.onSelectNode(change.id);
    }
    if (Object.keys(moves).length > 0) props.onPreviewMove(moves);
  };

  const onDrop = (event: DragEvent) => {
    event.preventDefault();
    const type = event.dataTransfer.getData(DRAG_MIME) as NodeType | "";
    if (!type) return;
    props.onDropNode(type, screenToFlowPosition({ x: event.clientX, y: event.clientY }));
  };

  const addAtCentre = (type: NodeType) => {
    const box = wrapper.current?.getBoundingClientRect();
    const centre = screenToFlowPosition({
      x: (box?.left ?? 0) + (box?.width ?? 0) / 2,
      y: (box?.top ?? 0) + (box?.height ?? 0) / 2,
    });
    props.onDropNode(type, {
      x: Math.round(centre.x - NODE_SIZE.width / 2),
      y: Math.round(centre.y - NODE_SIZE.height / 2),
    });
  };

  return (
    <div ref={wrapper} className="relative size-full">
      <ReactFlow<WorkflowFlowNode>
        aria-label="Workflow canvas"
        forceColorMode={colorMode}
        nodes={nodes}
        edges={edges}
        nodeTypes={nodeTypes}
        onNodesChange={onNodesChange}
        onNodeDragStop={props.onCommitMove}
        onConnect={(connection) => {
          props.onConnect(connection);
        }}
        isValidConnection={(connection) => checkConnection(graph, connection) === null}
        onEdgeClick={(_, edge) => {
          props.onSelectEdge(edge.id);
        }}
        onNodeClick={(_, node) => {
          props.onSelectNode(node.id);
        }}
        onPaneClick={() => {
          props.onSelectNode(null);
        }}
        onMoveEnd={(_, viewport) => {
          props.onViewportChange(viewport);
        }}
        onDragOver={(event) => {
          event.preventDefault();
          event.dataTransfer.dropEffect = "copy";
        }}
        onDrop={onDrop}
        deleteKeyCode={null}
        defaultViewport={state.view.viewport}
        fitView={graph.nodes.length > 0}
        minZoom={0.2}
        maxZoom={2}
      >
        <Background variant={BackgroundVariant.Dots} gap={20} size={1.5} className="!bg-muted/40" />
        <Controls
          showInteractive={false}
          className="overflow-hidden !rounded-lg !border !shadow-sm [&_button]:!border-border [&_button]:!bg-card [&_button:hover]:!bg-accent"
        />
        <MiniMap
          pannable
          zoomable
          ariaLabel="Workflow minimap"
          className="overflow-hidden !rounded-lg !border !shadow-sm"
          nodeBorderRadius={6}
          nodeColor={(node: WorkflowFlowNode) => sectionFor(node.data.node.type).minimap}
          maskColor={colorMode === "dark" ? "rgb(2 6 23 / 0.55)" : "rgb(100 116 139 / 0.12)"}
        />
      </ReactFlow>
      {graph.nodes.length === 0 && (
        <EmptyCanvasGuide
          onAddTrigger={addAtCentre}
          {...(props.onOpenAssistant ? { onOpenAssistant: props.onOpenAssistant } : {})}
        />
      )}
    </div>
  );
}

export function Canvas(props: CanvasProps) {
  return (
    <ReactFlowProvider>
      <Flow {...props} />
    </ReactFlowProvider>
  );
}
