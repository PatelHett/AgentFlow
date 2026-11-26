import { Button } from "@/components/ui/button";

import type { AgentVersionDto } from "../agentApi";

export interface VersionHistoryProps {
  versions: AgentVersionDto[];
  canWrite: boolean;
  busy: boolean;
  onRestore: (version: number) => void;
}

/** Version history: author, time, change note and a diff of the system prompt against the
 * previous version. Restore copies a version into the Draft; it never alters history. */
export function VersionHistory({ versions, canWrite, busy, onRestore }: VersionHistoryProps) {
  if (versions.length === 0)
    return <p className="text-sm text-muted-foreground">Nothing published yet.</p>;
  return (
    <ol aria-label="Version history" className="space-y-3">
      {versions.map((version) => (
        <li key={version.id} className="space-y-1 rounded-md border p-3">
          <div className="flex items-center justify-between gap-2">
            <p className="text-sm font-medium">
              Version {version.version}
              <span className="ml-2 text-xs font-normal text-muted-foreground">
                {new Date(version.created_at).toLocaleString()} by{" "}
                {version.published_by_id ? version.published_by_id.slice(0, 8) : "unknown"}
              </span>
            </p>
            {canWrite && (
              <Button
                type="button"
                size="sm"
                variant="outline"
                disabled={busy}
                aria-label={`Restore version ${String(version.version)}`}
                onClick={() => {
                  onRestore(version.version);
                }}
              >
                Restore
              </Button>
            )}
          </div>
          {version.change_note && <p className="text-sm">{version.change_note}</p>}
          {version.prompt_diff ? (
            // plain text, never HTML: a prompt is data (ADR-031)
            <pre
              aria-label={`System prompt changes in version ${String(version.version)}`}
              className="overflow-x-auto rounded bg-muted p-2 text-xs"
            >
              {version.prompt_diff}
            </pre>
          ) : (
            version.version > 1 && (
              <p className="text-xs text-muted-foreground">System prompt unchanged.</p>
            )
          )}
        </li>
      ))}
    </ol>
  );
}
