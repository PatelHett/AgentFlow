"use client";

import type { WorkflowGraph } from "@agentflow/workflow-schema";
import { useEffect, useMemo, useState } from "react";

import { Button } from "@/components/ui/button";
import {
  getVersion,
  listVersions,
  type WorkflowVersionDto,
  type WorkflowVersionSummary,
} from "@/lib/apiClient";

import { loadWorkflowGraph } from "../model/serialization";
import { describeDiff, diffGraphs, type EdgeRef, type GraphDiff } from "../model/versionDiff";
import { relativeTime } from "../runs/relativeTime";

export interface VersionsApi {
  list: (organizationId: string, workflowId: string) => Promise<WorkflowVersionSummary[]>;
  get: (organizationId: string, workflowId: string, version: number) => Promise<WorkflowVersionDto>;
}

// Wrapped, not referenced: the module may load where the client is partly mocked.
const DEFAULT_API: VersionsApi = {
  list: (organizationId, workflowId) => listVersions(organizationId, workflowId),
  get: (organizationId, workflowId, n) => getVersion(organizationId, workflowId, n),
};

type Listing =
  | { status: "loading" }
  | { status: "error" }
  | { status: "ready"; versions: WorkflowVersionSummary[] };

type Comparison =
  | { status: "loading" }
  | { status: "error"; message: string }
  | { status: "ready"; from: number; to: number; diff: GraphDiff };

/**
 * The Versions tab: the saved Workflow Versions newest first, a comparison of any two, and
 * Restore, which loads a version onto the canvas as an unsaved, undoable edit. Versions are
 * immutable; saving the restored canvas makes a new version.
 */
export function VersionsPanel({
  organizationId,
  workflowId,
  currentVersion,
  dirty,
  onRestore,
  api = DEFAULT_API,
  now = Date.now,
}: {
  organizationId: string;
  workflowId: string;
  /** The saved version the canvas started from (null before the first save). */
  currentVersion: number | null;
  dirty: boolean;
  onRestore: (graph: WorkflowGraph, version: number) => void;
  api?: VersionsApi;
  now?: () => number;
}) {
  const [listing, setListing] = useState<Listing>({ status: "loading" });
  const [selected, setSelected] = useState<number[]>([]);
  const [result, setResult] = useState<{ key: string; value: Comparison } | null>(null);
  const [confirming, setConfirming] = useState<number | null>(null);
  const [problem, setProblem] = useState("");
  const [cache] = useState(() => new Map<number, Promise<WorkflowVersionDto>>());

  const fetchVersion = useMemo(
    () => (n: number) => {
      let pending = cache.get(n);
      if (pending === undefined) {
        pending = api.get(organizationId, workflowId, n);
        pending.catch(() => cache.delete(n)); // a failure is retried next time
        cache.set(n, pending);
      }
      return pending;
    },
    [api, cache, organizationId, workflowId],
  );

  // Listed again when the current version changes (a save adds one).
  useEffect(() => {
    const guard = { cancelled: false };
    api.list(organizationId, workflowId).then(
      (versions) => {
        if (guard.cancelled) return;
        const newestFirst = [...versions].sort((a, b) => b.version_number - a.version_number);
        setListing({ status: "ready", versions: newestFirst });
      },
      () => {
        if (!guard.cancelled) setListing({ status: "error" });
      },
    );
    return () => {
      guard.cancelled = true;
    };
  }, [api, organizationId, workflowId, currentVersion]);

  const pair = selected.length === 2 ? [...selected].sort((a, b) => a - b) : null;
  const from = pair?.[0];
  const to = pair?.[1];
  const pairKey = from === undefined || to === undefined ? null : `${String(from)}-${String(to)}`;
  // The result is kept with the pair it belongs to; any other pair reads as loading.
  const comparison: Comparison | null =
    pairKey === null ? null : result?.key === pairKey ? result.value : { status: "loading" };
  useEffect(() => {
    if (from === undefined || to === undefined) return;
    const key = `${String(from)}-${String(to)}`;
    const setComparison = (value: Comparison) => {
      setResult({ key, value });
    };
    const guard = { cancelled: false };
    Promise.all([fetchVersion(from), fetchVersion(to)]).then(
      ([a, b]) => {
        if (guard.cancelled) return;
        const left = loadWorkflowGraph(a.definition);
        const right = loadWorkflowGraph(b.definition);
        if (!left.ok || !right.ok) {
          const bad = left.ok ? to : from;
          setComparison({
            status: "error",
            message: `Version ${String(bad)} was saved in an older format and cannot be compared.`,
          });
          return;
        }
        setComparison({ status: "ready", from, to, diff: diffGraphs(left.graph, right.graph) });
      },
      () => {
        if (!guard.cancelled) {
          setComparison({ status: "error", message: "The versions could not be loaded." });
        }
      },
    );
    return () => {
      guard.cancelled = true;
    };
  }, [from, to, fetchVersion]);

  const toggle = (n: number) => {
    setSelected((current) =>
      current.includes(n) ? current.filter((v) => v !== n) : [...current, n].slice(-2),
    );
  };

  const restore = async (n: number) => {
    setConfirming(null);
    setProblem("");
    try {
      const version = await fetchVersion(n);
      const parsed = loadWorkflowGraph(version.definition);
      if (!parsed.ok) {
        setProblem(`Version ${String(n)} was saved in an older format and cannot be restored.`);
        return;
      }
      onRestore(parsed.graph, n);
    } catch {
      setProblem(`Version ${String(n)} could not be loaded. Try again.`);
    }
  };

  const askRestore = (n: number) => {
    if (dirty) setConfirming(n);
    else void restore(n);
  };

  if (listing.status === "loading") {
    return <p className="p-6 text-sm text-muted-foreground">Loading versions…</p>;
  }
  if (listing.status === "error") {
    return (
      <p role="alert" className="p-6 text-sm text-destructive">
        The versions could not be loaded. Try again later.
      </p>
    );
  }
  if (listing.versions.length === 0) {
    return (
      <p className="p-6 text-sm text-muted-foreground">
        No saved versions yet. Save the workflow to create version 1.
      </p>
    );
  }

  const at = now();
  return (
    <div className="flex min-h-0 flex-1 flex-col gap-4 overflow-auto p-4 md:flex-row">
      <section aria-label="Saved versions" className="w-full space-y-3 md:w-80 md:shrink-0">
        <p className="text-xs text-muted-foreground">
          Select two versions to compare them. Restore loads a version onto the canvas; saving it
          makes a new version.
        </p>
        {problem && (
          <p role="alert" className="text-sm text-destructive">
            {problem}
          </p>
        )}
        <ul className="space-y-2">
          {listing.versions.map((v) => {
            const n = v.version_number;
            const current = n === currentVersion;
            const when = relativeTime(v.created_at, at);
            return (
              <li key={v.id} className="rounded-lg border bg-card p-3 text-sm">
                <div className="flex items-start gap-2">
                  <input
                    type="checkbox"
                    className="mt-1"
                    aria-label={`Compare version ${String(n)}`}
                    checked={selected.includes(n)}
                    onChange={() => {
                      toggle(n);
                    }}
                  />
                  <div className="min-w-0 flex-1">
                    <h3 className="font-medium">
                      Version {String(n)}
                      {current && (
                        <span className="ml-2 rounded-full bg-muted px-1.5 py-0.5 text-xs text-muted-foreground">
                          Current
                        </span>
                      )}
                    </h3>
                    <p className="text-xs text-muted-foreground" title={v.created_at}>
                      {when ? `Saved ${when}` : "Saved"}
                      {v.created_by_name ? ` by ${v.created_by_name}` : ""}
                    </p>
                  </div>
                  <Button
                    size="sm"
                    variant="outline"
                    aria-label={`Restore version ${String(n)}`}
                    disabled={current && !dirty}
                    title={current && !dirty ? "This version is already on the canvas" : undefined}
                    onClick={() => {
                      askRestore(n);
                    }}
                  >
                    Restore
                  </Button>
                </div>
                {confirming === n && (
                  <div
                    role="alertdialog"
                    aria-label={`Restore version ${String(n)}?`}
                    className="mt-2 space-y-2 rounded-md border border-destructive/30 bg-destructive/5 p-2 text-xs"
                  >
                    <p>
                      The canvas has unsaved edits. Restoring version {String(n)} replaces them on
                      the canvas; Undo brings them back.
                    </p>
                    <div className="flex gap-2">
                      <Button size="sm" onClick={() => void restore(n)}>
                        Restore anyway
                      </Button>
                      <Button
                        size="sm"
                        variant="outline"
                        onClick={() => {
                          setConfirming(null);
                        }}
                      >
                        Cancel
                      </Button>
                    </div>
                  </div>
                )}
              </li>
            );
          })}
        </ul>
      </section>
      <div className="min-w-0 flex-1">
        <ComparisonView comparison={comparison} />
      </div>
    </div>
  );
}

const edgeText = (e: EdgeRef) => `${e.from} → ${e.to}${e.handle ? ` (${e.handle})` : ""}`;

function ComparisonView({ comparison }: { comparison: Comparison | null }) {
  if (comparison === null) {
    return (
      <p className="p-2 text-sm text-muted-foreground">
        Select two versions to see what changed between them.
      </p>
    );
  }
  if (comparison.status === "loading") {
    return <p className="p-2 text-sm text-muted-foreground">Comparing…</p>;
  }
  if (comparison.status === "error") {
    return (
      <p role="alert" className="p-2 text-sm text-destructive">
        {comparison.message}
      </p>
    );
  }
  const { diff, from, to } = comparison;
  const title = `Changes from version ${String(from)} to version ${String(to)}`;
  return (
    <section aria-label={title} className="space-y-4 rounded-lg border bg-card p-4 text-sm">
      <div>
        <h2 className="font-semibold">{title}</h2>
        <p className="text-muted-foreground">{describeDiff(diff)}</p>
      </div>
      {diff.addedNodes.length > 0 && (
        <DiffList title="Steps added">
          {diff.addedNodes.map((n) => (
            <li key={n.id}>
              {n.label} <span className="text-muted-foreground">({n.type})</span>
            </li>
          ))}
        </DiffList>
      )}
      {diff.removedNodes.length > 0 && (
        <DiffList title="Steps removed">
          {diff.removedNodes.map((n) => (
            <li key={n.id}>
              {n.label} <span className="text-muted-foreground">({n.type})</span>
            </li>
          ))}
        </DiffList>
      )}
      {diff.changedNodes.length > 0 && (
        <DiffList title="Steps changed">
          {diff.changedNodes.map((n) => (
            <li key={n.id} className="space-y-1">
              <p>
                {n.label} <span className="text-muted-foreground">({n.type})</span>
              </p>
              <ul className="space-y-1 pl-4">
                {n.changes.map((c) => (
                  <li key={c.field} className="break-words font-mono text-xs">
                    <span className="font-semibold">{c.field}</span>: {c.before} → {c.after}
                  </li>
                ))}
              </ul>
            </li>
          ))}
        </DiffList>
      )}
      {diff.addedEdges.length > 0 && (
        <DiffList title="Connections added">
          {diff.addedEdges.map((e) => (
            <li key={edgeText(e)}>{edgeText(e)}</li>
          ))}
        </DiffList>
      )}
      {diff.removedEdges.length > 0 && (
        <DiffList title="Connections removed">
          {diff.removedEdges.map((e) => (
            <li key={edgeText(e)}>{edgeText(e)}</li>
          ))}
        </DiffList>
      )}
    </section>
  );
}

function DiffList({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <div>
      <h3 className="mb-1 font-medium">{title}</h3>
      <ul className="list-disc space-y-1 pl-5">{children}</ul>
    </div>
  );
}
