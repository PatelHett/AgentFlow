"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useCallback, useEffect, useRef, useState } from "react";

import { Button } from "@/components/ui/button";

import { ApiError, listExecutions, listWorkflowNames } from "./api";
import { formatDateTime, formatDuration } from "./components/format";
import { StatusLabel } from "./components/StatusLabel";
import { ExecutionNotFound } from "./ExecutionScreen";
import { escapeText } from "./model/payload";
import { EXECUTION_STATUSES, UUID_RE, type ExecutionInfo } from "./model/schemas";

interface Filters {
  status: string;
  workflowId: string;
}
const NO_FILTERS: Filters = { status: "", workflowId: "" };

export function ExecutionList({ organizationId }: { organizationId: string }) {
  const router = useRouter();
  const valid = UUID_RE.test(organizationId);
  const [filters, setFilters] = useState<Filters>(NO_FILTERS);
  const [items, setItems] = useState<ExecutionInfo[]>([]);
  const [cursor, setCursor] = useState<string | null>(null);
  const [state, setState] = useState<"loading" | "ready" | "error">("loading");
  const [names, setNames] = useState<Map<string, string>>(new Map());
  const requestId = useRef(0);

  const fetchPage = useCallback(
    async (next: string | null, current: Filters, append: boolean) => {
      const id = ++requestId.current;
      const load = async (after: string | null, add: boolean): Promise<void> => {
        try {
          const page = await listExecutions(organizationId, {
            ...(current.status ? { status: current.status } : {}),
            ...(current.workflowId ? { workflowId: current.workflowId } : {}),
            cursor: after,
          });
          if (id !== requestId.current) return;
          setItems((prev) => (add ? [...prev, ...page.items] : page.items));
          setCursor(page.next_cursor);
          setState("ready");
        } catch (error) {
          if (id !== requestId.current) return;
          if (error instanceof ApiError && error.status === 401) {
            router.replace("/login");
          } else if (error instanceof ApiError && error.status === 422 && after !== null) {
            // A rejected cursor is discarded: start again from the first page, keeping the filters.
            await load(null, false);
          } else {
            setState("error");
          }
        }
      };
      await load(next, append);
    },
    [organizationId, router],
  );

  useEffect(() => {
    if (!valid) return;
    void fetchPage(null, filters, false);
  }, [valid, filters, fetchPage]);

  useEffect(() => {
    if (!valid) return;
    listWorkflowNames(organizationId).then(setNames, () => undefined);
  }, [organizationId, valid]);

  if (!valid) return <ExecutionNotFound organizationId={organizationId} />;

  const filtered = filters.status !== "" || filters.workflowId !== "";
  const workflowOptions = [...names.entries()];

  return (
    <main className="mx-auto max-w-6xl space-y-5 p-8">
      <div className="flex items-center justify-between">
        <h1 className="text-2xl font-semibold tracking-tight">Executions</h1>
        <Link href="/workflows" className="text-sm underline">
          Workflows
        </Link>
      </div>

      <div className="flex flex-wrap items-end gap-4 rounded-lg border bg-muted/40 p-3">
        <label className="space-y-1 text-sm">
          <span className="block text-muted-foreground">Status</span>
          <select
            value={filters.status}
            onChange={(event) => {
              setState("loading");
              setFilters({ ...filters, status: event.target.value });
            }}
            className="select-field"
          >
            <option value="">All</option>
            {EXECUTION_STATUSES.map((s) => (
              <option key={s} value={s}>
                {s.charAt(0) + s.slice(1).toLowerCase().replace("_", " ")}
              </option>
            ))}
          </select>
        </label>
        <label className="space-y-1 text-sm">
          <span className="block text-muted-foreground">Workflow</span>
          <select
            value={filters.workflowId}
            onChange={(event) => {
              setState("loading");
              setFilters({ ...filters, workflowId: event.target.value });
            }}
            className="select-field"
          >
            <option value="">All</option>
            {workflowOptions.map(([id, name]) => (
              <option key={id} value={id}>
                {escapeText(name)}
              </option>
            ))}
          </select>
        </label>
      </div>

      {state === "ready" && items.length === 0 ? (
        filtered ? (
          <div className="space-y-2 rounded-lg border bg-card p-5 text-sm shadow-sm">
            <p>No Executions match these filters</p>
            <Button
              variant="outline"
              size="sm"
              onClick={() => {
                setState("loading");
                setFilters(NO_FILTERS);
              }}
            >
              Clear filters
            </Button>
          </div>
        ) : (
          <div className="rounded-lg border bg-card p-5 text-sm shadow-sm">
            <p>No Executions yet</p>
            <p className="text-muted-foreground">
              Executions appear here once a workflow runs. Start from your{" "}
              <Link href="/workflows" className="underline">
                workflows
              </Link>
              .
            </p>
          </div>
        )
      ) : (
        (items.length > 0 || state === "error") && (
          <div className="overflow-x-auto rounded-lg border bg-card shadow-sm">
            <table className="w-full text-sm">
              <thead>
                <tr className="border-b bg-muted/50 text-left text-xs uppercase tracking-wide text-muted-foreground">
                  <th className="px-3 py-2.5 font-medium">Status</th>
                  <th className="px-3 py-2.5 font-medium">Workflow</th>
                  <th className="px-3 py-2.5 font-medium">Version</th>
                  <th className="px-3 py-2.5 font-medium">Trigger</th>
                  <th className="px-3 py-2.5 font-medium">Started</th>
                  <th className="px-3 py-2.5 font-medium">Duration</th>
                  <th className="px-3 py-2.5 font-medium">Tokens</th>
                  <th>
                    <span className="sr-only">Open</span>
                  </th>
                </tr>
              </thead>
              <tbody>
                {items.map((e) => (
                  <tr key={e.id} className="border-b last:border-0 hover:bg-accent/50">
                    <td className="px-3 py-3">
                      <StatusLabel status={e.status} raw={e.rawStatus} />
                    </td>
                    <td className="px-3">
                      {names.has(e.workflow_id)
                        ? escapeText(names.get(e.workflow_id) ?? "")
                        : e.workflow_id.slice(0, 8)}
                    </td>
                    <td className="px-3 font-mono text-xs">{e.workflow_version_id.slice(0, 8)}</td>
                    <td className="px-3">
                      <span>{escapeText(e.trigger_type)}</span>
                      {e.playground && (
                        <span className="ml-2 rounded-full border border-violet-600 px-2 py-0.5 text-xs font-semibold text-violet-700 dark:text-violet-300">
                          playground
                        </span>
                      )}
                    </td>
                    <td className="px-3">{formatDateTime(e.started_at ?? e.created_at)}</td>
                    <td className="px-3">
                      {e.duration_ms === null ? "" : formatDuration(e.duration_ms)}
                    </td>
                    <td className="px-3">{e.usage === null ? "" : String(e.usage.total_tokens)}</td>
                    <td className="px-3 text-right">
                      <Link
                        href={`/executions/${organizationId}/${e.id}`}
                        aria-label={`Open Execution ${e.id.slice(0, 8)}`}
                        className="rounded-md border px-2.5 py-1 text-xs font-medium hover:bg-accent"
                      >
                        Open
                      </Link>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )
      )}

      {state === "loading" && <p className="text-sm text-muted-foreground">Loading…</p>}
      {state === "error" && (
        <div role="alert" className="flex items-center gap-3 text-sm text-destructive">
          <span>The Executions could not be loaded</span>
          <Button
            variant="outline"
            size="sm"
            onClick={() => {
              setState("loading");
              void fetchPage(cursor, filters, cursor !== null);
            }}
          >
            Try again
          </Button>
        </div>
      )}
      {state === "ready" && cursor !== null && (
        <Button
          variant="outline"
          onClick={() => {
            setState("loading");
            void fetchPage(cursor, filters, true);
          }}
        >
          Load more
        </Button>
      )}
    </main>
  );
}
