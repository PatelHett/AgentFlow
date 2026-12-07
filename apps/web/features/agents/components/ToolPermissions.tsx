import type { ExecutionMode, ToolDto } from "../agentApi";

export interface ToolPermissionsProps {
  catalogue: ToolDto[];
  selected: string[];
  mode: ExecutionMode;
  readOnly: boolean;
  onToggle: (tool: string) => void;
}

/** Tool permissions with a sensitivity indicator per Tool. The list is the ONLY source of what
 * an Agent may use: a prompt can never grant a Tool, and the backend enforces it. */
export function ToolPermissions({
  catalogue,
  selected,
  mode,
  readOnly,
  onToggle,
}: ToolPermissionsProps) {
  return (
    <fieldset className="space-y-2" disabled={readOnly}>
      <legend className="text-sm font-medium">Tool permissions</legend>
      <p className="text-xs text-muted-foreground">
        Only the Tools ticked here (and granted to your organization by an Admin) are available to
        this Agent. Writing in the prompt that a Tool is allowed changes nothing.
      </p>
      <ul className="divide-y rounded-md border">
        {catalogue.map((tool) => {
          const checked = selected.includes(tool.name);
          const conflict = checked && tool.sensitive && mode === "autonomous";
          return (
            <li key={tool.name} className="flex items-start gap-3 p-3">
              <input
                id={`tool-${tool.name}`}
                type="checkbox"
                className="mt-1"
                checked={checked}
                onChange={() => {
                  onToggle(tool.name);
                }}
              />
              <div className="flex-1 space-y-1">
                <label htmlFor={`tool-${tool.name}`} className="font-mono text-sm">
                  {tool.name}
                </label>
                <p className="text-xs text-muted-foreground">{tool.description}</p>
                <div className="flex flex-wrap gap-2 text-xs">
                  {tool.sensitive ? (
                    <span className="rounded bg-amber-100 px-1.5 py-0.5 text-amber-900 dark:bg-amber-500/15 dark:text-amber-200">
                      Sensitive: always needs an approval
                    </span>
                  ) : (
                    <span className="rounded bg-emerald-100 px-1.5 py-0.5 text-emerald-900 dark:bg-emerald-500/15 dark:text-emerald-200">
                      Read-only: runs directly
                    </span>
                  )}
                  {!tool.enabled && (
                    <span className="rounded bg-slate-200 px-1.5 py-0.5 text-slate-800 dark:bg-slate-700 dark:text-slate-100">
                      Not granted to this organization
                    </span>
                  )}
                </div>
                {conflict && (
                  <p role="alert" className="text-xs text-destructive">
                    Autonomous mode cannot use a Sensitive Tool: switch to Approval mode or untick
                    it.
                  </p>
                )}
              </div>
            </li>
          );
        })}
      </ul>
    </fieldset>
  );
}
