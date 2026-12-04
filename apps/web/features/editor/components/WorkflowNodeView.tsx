import { Handle, Position, type Node, type NodeProps } from "@xyflow/react";

import { cn } from "@/lib/utils";

import { acceptsInput, sourceHandles, specFor, type WorkflowNode } from "../model/catalog";
import { configSummary, NodeIcon } from "./nodeVisuals";

export type WorkflowFlowNode = Node<{ node: WorkflowNode; issueCount: number }, "workflow">;

const HANDLE =
  "!size-3 !rounded-full !border-2 !border-card !bg-slate-400 transition-colors hover:!bg-primary dark:!bg-slate-500";

export function WorkflowNodeView({ data, selected }: NodeProps<WorkflowFlowNode>) {
  const { node, issueCount } = data;
  const handles = sourceHandles(node.type, node.config);
  const named = handles.filter((h): h is string => h !== null);
  const summary = configSummary(node);
  const issues = `${String(issueCount)} validation ${issueCount === 1 ? "issue" : "issues"}`;
  return (
    <div
      className={cn(
        "relative w-[240px] rounded-xl border bg-card px-3 py-2.5 shadow-sm transition-shadow hover:shadow-md",
        selected && "border-ring ring-2 ring-ring/40",
        issueCount > 0 && "border-destructive",
        issueCount > 0 && selected && "ring-destructive/30",
      )}
      // Branch handles sit at even heights on the right edge; leave room for each label.
      style={named.length > 2 ? { minHeight: named.length * 22 + 28 } : undefined}
    >
      {acceptsInput(node.type) && (
        <Handle type="target" position={Position.Left} className={HANDLE} />
      )}
      <div className={cn("flex items-start gap-2.5", named.length > 0 && "pr-10")}>
        <NodeIcon type={node.type} />
        <div className="min-w-0 flex-1">
          <p className="truncate text-sm leading-5 font-semibold">{node.metadata.label}</p>
          <p className="truncate text-xs text-muted-foreground">{specFor(node.type).label}</p>
        </div>
      </div>
      <p
        className={cn(
          "mt-2 truncate border-t pt-1.5 text-xs",
          summary.missing ? "text-amber-700 italic dark:text-amber-300" : "text-muted-foreground",
        )}
        title={summary.text}
      >
        {summary.text}
      </p>
      {issueCount > 0 && (
        <span
          title={issues}
          className="absolute -top-2 -right-2 inline-flex h-5 min-w-5 items-center justify-center rounded-full bg-destructive px-1.5 text-[11px] font-semibold text-destructive-foreground shadow"
        >
          <span aria-hidden>{issueCount}</span>
          <span className="sr-only">{issues}</span>
        </span>
      )}
      {handles.map((handle, index) => {
        if (handle === null) {
          return <Handle key="out" type="source" position={Position.Right} className={HANDLE} />;
        }
        const top = `${String(((index + 1) * 100) / (handles.length + 1))}%`;
        return (
          <span key={handle}>
            <span
              aria-hidden
              className="pointer-events-none absolute right-2.5 max-w-[4.5rem] -translate-y-1/2 truncate text-[10px] font-medium text-muted-foreground"
              style={{ top }}
            >
              {handle}
            </span>
            <Handle
              id={handle}
              type="source"
              position={Position.Right}
              className={HANDLE}
              style={{ top }}
              title={`${handle} branch`}
            />
          </span>
        );
      })}
    </div>
  );
}
