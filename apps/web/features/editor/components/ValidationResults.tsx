import type { ValidationReport } from "@agentflow/workflow-schema";

export function ValidationResults({ report }: { report: ValidationReport | null }) {
  if (!report) return null;
  return (
    <section
      aria-label="Validation results"
      className="max-h-40 overflow-y-auto border-t bg-card p-3"
    >
      <h2 className="text-sm font-semibold">
        {report.valid ? "Workflow is valid" : "Workflow has errors"}{" "}
        <span className="font-normal text-muted-foreground">
          ({report.error_count} errors, {report.warning_count} warnings)
        </span>
      </h2>
      <ul className="mt-1 space-y-1 text-xs">
        {report.issues.map((issue, index) => (
          <li key={`${issue.code}-${issue.node_id ?? ""}-${issue.edge_id ?? ""}-${String(index)}`}>
            <strong className={issue.severity === "error" ? "text-destructive" : "text-amber-700"}>
              {issue.severity}
            </strong>{" "}
            <code>{issue.code}</code>
            {issue.node_id ? ` (${issue.node_id})` : ""}: {issue.message}{" "}
            {issue.suggested_resolution}
          </li>
        ))}
      </ul>
    </section>
  );
}
