import { MAX_DELEGATES } from "../model";

export interface DelegateOption {
  /** The pinned Agent Version id stored in `delegates`. */
  versionId: string;
  agentName: string;
  version: number;
}

export interface DelegatePickerProps {
  options: DelegateOption[];
  selected: string[];
  depth: number;
  readOnly: boolean;
  onToggle: (versionId: string) => void;
}

/** Which published Agent Versions this Agent may call as Tools (ADR-025). Each appears to the
 * Agent as `agent.<name>`; a delegate's Tools come from its own Agent Version and the
 * organization's Grants only, and the backend enforces depth, cycles and budgets. */
export function DelegatePicker({
  options,
  selected,
  depth,
  readOnly,
  onToggle,
}: DelegatePickerProps) {
  const full = selected.length >= MAX_DELEGATES;
  return (
    <fieldset className="space-y-2" disabled={readOnly}>
      <legend className="text-lg font-medium">Delegates</legend>
      <p className="text-xs text-muted-foreground">
        This Agent may call the ticked Agent Versions as Tools. A delegate uses only its own Tools
        and the organization&apos;s Grants; nothing in a prompt changes that. Delegates share this
        Agent&apos;s tool-call and token budget.
      </p>
      {depth === 0 && (
        <p role="status" className="text-xs text-amber-900 dark:text-amber-200">
          Delegation depth is 0, so delegates cannot be used: set the depth to 1 or 2, or remove
          them.
        </p>
      )}
      {options.length === 0 ? (
        <p className="text-sm text-muted-foreground">
          No other published Agents yet. Publish another Agent to delegate to it.
        </p>
      ) : (
        <ul className="divide-y rounded-md border">
          {options.map((option) => {
            const checked = selected.includes(option.versionId);
            return (
              <li key={option.versionId} className="flex items-start gap-3 p-3">
                <input
                  id={`delegate-${option.versionId}`}
                  type="checkbox"
                  className="mt-1"
                  checked={checked}
                  disabled={!checked && full}
                  onChange={() => {
                    onToggle(option.versionId);
                  }}
                />
                <label htmlFor={`delegate-${option.versionId}`} className="font-mono text-sm">
                  {`agent.${option.agentName}`}
                </label>
                <span className="text-xs text-muted-foreground">
                  Pinned to version {option.version}
                </span>
              </li>
            );
          })}
        </ul>
      )}
    </fieldset>
  );
}
