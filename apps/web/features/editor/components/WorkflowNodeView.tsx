import { Handle, Position, type Node, type NodeProps } from "@xyflow/react";

import { cn } from "@/lib/utils";

import { acceptsInput, sourceHandles, specFor, type WorkflowNode } from "../model/catalog";

export type WorkflowFlowNode = Node<{ node: WorkflowNode; issueCount: number }, "workflow">;

export function WorkflowNodeView({ data, selected }: NodeProps<WorkflowFlowNode>) {
  const { node, issueCount } = data;
  const handles = sourceHandles(node.type);
  return (
    <div
      className={cn(
        "w-[220px] rounded-md border bg-card px-3 py-2 shadow-sm",
        selected && "ring-2 ring-ring",
        issueCount > 0 && "border-destructive",
      )}
    >
      {acceptsInput(node.type) && <Handle type="target" position={Position.Left} />}
      <p className="truncate text-sm font-medium">{node.metadata.label}</p>
      <p className="truncate text-xs text-muted-foreground">{specFor(node.type).label}</p>
      {issueCount > 0 && (
        <p className="mt-1 text-xs font-medium text-destructive">
          {issueCount} validation {issueCount === 1 ? "issue" : "issues"}
        </p>
      )}
      {handles.map((handle, index) =>
        handle === null ? (
          <Handle key="out" type="source" position={Position.Right} />
        ) : (
          <Handle
            key={handle}
            id={handle}
            type="source"
            position={Position.Right}
            style={{ top: index === 0 ? "30%" : "70%" }}
            title={`${handle} branch`}
          />
        ),
      )}
    </div>
  );
}
