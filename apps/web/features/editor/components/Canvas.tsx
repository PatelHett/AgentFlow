"use client";

import {
  Background,
  Controls,
  MiniMap,
  ReactFlow,
  ReactFlowProvider,
  useReactFlow,
  type Edge,
  type NodeChangeset,
} from "@xyflow/react";
import "@xyflow/react/dist/style.css";
import { useMemo, type DragEvent } from "react";

import { checkConnection } from "../model/connections";
import type { NodeType, Position } from "../model/catalog";
import type { EditorState, Viewport } from "../model/editorState";
import { DRAG_MIME } from "./NodePalette";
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
}

function Flow(props: CanvasProps) {
  const { state } = props;
  const { screenToFlowPosition } = useReactFlow();
  const { graph } = state.document;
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

  return (
    <ReactFlow<WorkflowFlowNode>
      aria-label="Workflow canvas"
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
      <Background gap={20} />
      <Controls />
      <MiniMap pannable zoomable ariaLabel="Workflow minimap" />
    </ReactFlow>
  );
}

export function Canvas(props: CanvasProps) {
  return (
    <ReactFlowProvider>
      <Flow {...props} />
    </ReactFlowProvider>
  );
}
