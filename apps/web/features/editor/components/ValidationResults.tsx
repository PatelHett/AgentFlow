import type { ValidationIssue, ValidationReport } from "@agentflow/workflow-schema";
import {
  ChevronRight,
  CircleCheck,
  OctagonExclamationPoint,
  TriangleExclamationPoint,
  X,
} from "lucide-react";

import { cn } from "@/lib/utils";

import type { WorkflowNode } from "../model/catalog";

export interface ValidationResultsProps {
  report: ValidationReport | null;
  /** The graph's nodes, to name the node of an issue by its label. */
  nodes?: WorkflowNode[];
  /** Select (and reveal) the node an issue is about. */
  onSelectNode?: (id: string) => void;
  onDismiss?: () => void;
}

function plural(count: number, word: string): string {
  return `${String(count)} ${word}${count === 1 ? "" : "s"}`;
}

function IssueBody({ issue, nodeLabel }: { issue: ValidationIssue; nodeLabel: string | null }) {
  const error = issue.severity === "error";
  const Icon = error ? OctagonExclamationPoint : TriangleExclamationPoint;
  return (
    <>
      <Icon
        aria-hidden
        className={cn(
          "mt-0.5 size-4 shrink-0",
          error ? "text-destructive" : "text-amber-600 dark:text-amber-300",
        )}
      />
      <span className="min-w-0 flex-1">
        <span className="sr-only">{issue.severity}: </span>
        <span className="block text-sm text-foreground">{issue.message}</span>
        {issue.suggested_resolution && (
          <span className="block text-xs text-muted-foreground">{issue.suggested_resolution}</span>
        )}
      </span>
      {nodeLabel !== null && (
        <span className="ml-2 shrink-0 rounded-full border bg-muted px-2 py-0.5 text-xs text-muted-foreground">
          {nodeLabel}
        </span>
      )}
    </>
  );
}

export function ValidationResults({
  report,
  nodes,
  onSelectNode,
  onDismiss,
}: ValidationResultsProps) {
  if (!report) return null;
  const labelOf = (id: string) => nodes?.find((n) => n.id === id)?.metadata.label ?? id;
  return (
    <section aria-label="Validation results" className="flex max-h-56 flex-col border-t bg-card">
      <header className="flex items-center gap-2 border-b px-4 py-2">
        {report.valid ? (
          <CircleCheck aria-hidden className="size-4 text-emerald-600 dark:text-emerald-400" />
        ) : (
          <OctagonExclamationPoint aria-hidden className="size-4 text-destructive" />
        )}
        <h2 className="text-sm font-semibold">
          {report.valid ? "Workflow is valid" : "Workflow has errors"}
        </h2>
        <span className="text-xs text-muted-foreground">
          {plural(report.error_count, "error")} · {plural(report.warning_count, "warning")}
        </span>
        {onDismiss && (
          <button
            type="button"
            aria-label="Dismiss validation results"
            title="Dismiss"
            onClick={onDismiss}
            className="ml-auto inline-flex size-7 items-center justify-center rounded-md text-muted-foreground hover:bg-accent hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
          >
            <X aria-hidden className="size-4" />
          </button>
        )}
      </header>
      {report.issues.length > 0 && (
        <ul className="divide-y overflow-y-auto">
          {report.issues.map((issue, index) => {
            const key = `${issue.code}-${issue.node_id ?? ""}-${issue.edge_id ?? ""}-${String(index)}`;
            const nodeId = issue.node_id ?? null;
            const nodeLabel = nodeId === null ? null : labelOf(nodeId);
            if (nodeId !== null && onSelectNode) {
              return (
                <li key={key}>
                  <button
                    type="button"
                    onClick={() => {
                      onSelectNode(nodeId);
                    }}
                    className="group flex w-full items-start gap-2.5 px-4 py-2 text-left hover:bg-accent focus-visible:bg-accent focus-visible:outline-none"
                  >
                    <span className="sr-only">Show {nodeLabel}: </span>
                    <IssueBody issue={issue} nodeLabel={nodeLabel} />
                    <ChevronRight
                      aria-hidden
                      className="mt-0.5 size-4 shrink-0 text-muted-foreground opacity-0 group-hover:opacity-100"
                    />
                  </button>
                </li>
              );
            }
            return (
              <li key={key} className="flex items-start gap-2.5 px-4 py-2">
                <IssueBody issue={issue} nodeLabel={nodeLabel} />
              </li>
            );
          })}
        </ul>
      )}
    </section>
  );
}
