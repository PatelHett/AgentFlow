"use client";

import Link from "next/link";
import { RefreshCw } from "lucide-react";
import { useCallback, useEffect, useMemo, useRef, useState, type KeyboardEvent } from "react";

import { Button } from "@/components/ui/button";
import { getExecutionDetail, listExecutions } from "@/features/executions/api";
import { formatDateTime, formatDuration } from "@/features/executions/components/format";
import { RunGraph, nodeLabels } from "@/features/executions/components/RunGraph";
import { StepCard } from "@/features/executions/components/RunReport";
import { StatusLabel } from "@/features/executions/components/StatusLabel";
import { useRunDefinition } from "@/features/executions/components/useRunDefinition";
import { escapeText } from "@/features/executions/model/payload";
import {
  TERMINAL_EXECUTION,
  type ExecutionDetail,
  type ExecutionInfo,
  type StepInfo,
} from "@/features/executions/model/schemas";
import { cn } from "@/lib/utils";

import { relativeTime } from "./relativeTime";

type ListState =
  | { kind: "loading" }
  | { kind: "error" }
  | { kind: "ready"; items: ExecutionInfo[]; cursor: string | null };

const isLive = (status: string) => !TERMINAL_EXECUTION.includes(status);

const newestFirst = (items: ExecutionInfo[]) =>
  [...items].sort((a, b) => b.created_at.localeCompare(a.created_at));

/** A refreshed first page replaces the runs it contains; older pages already loaded stay. */
function mergeFirstPage(
  previous: ExecutionInfo[],
  previousCursor: string | null,
  page: { items: ExecutionInfo[]; next_cursor: string | null },
) {
  const fresh = new Set(page.items.map((r) => r.id));
  const kept = previous.filter((r) => !fresh.has(r.id));
  const keepsOlder = kept.length > 0 && previous.length > page.items.length;
  return {
    items: newestFirst([...page.items, ...kept]),
    cursor: keepsOlder ? previousCursor : page.next_cursor,
  };
}

/** The latest top-level attempt of one node. */
function stepOf(steps: readonly StepInfo[], nodeId: string): StepInfo | null {
  let found: StepInfo | null = null;
  for (const s of steps) {
    if (s.node_id !== nodeId || s.parent_step_id !== null) continue;
    if (found === null || s.attempt >= found.attempt) found = s;
  }
  return found;
}

/** The node worth looking at first: one that failed or waits for approval. */
function attentionNode(steps: readonly StepInfo[]): string | null {
  // Judge each node by its latest attempt: an earlier failure that a retry fixed is not a problem.
  const latest = steps.filter((x) => x.parent_step_id === null && stepOf(steps, x.node_id) === x);
  const s =
    latest.find((x) => x.status === "FAILED") ??
    latest.find((x) => x.status === "WAITING_APPROVAL");
  return s?.node_id ?? null;
}

function RunListItem({
  run,
  selected,
  now,
  onSelect,
  onMove,
}: {
  run: ExecutionInfo;
  selected: boolean;
  now: number;
  onSelect: () => void;
  onMove: (target: HTMLElement, delta: 1 | -1) => void;
}) {
  const started = run.started_at ?? run.created_at;
  const onKeyDown = (event: KeyboardEvent<HTMLLIElement>) => {
    if (event.key === "Enter" || event.key === " ") {
      event.preventDefault();
      onSelect();
    } else if (event.key === "ArrowDown" || event.key === "ArrowUp") {
      event.preventDefault();
      onMove(event.currentTarget, event.key === "ArrowDown" ? 1 : -1);
    }
  };
  return (
    <li
      role="option"
      aria-selected={selected}
      tabIndex={0}
      onClick={onSelect}
      onKeyDown={onKeyDown}
      className={cn(
        "cursor-pointer space-y-1 border-b px-3 py-2.5 outline-none hover:bg-muted/60",
        "focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring",
        selected && "bg-muted",
      )}
    >
      <div className="flex items-center justify-between gap-2">
        <span className="inline-flex items-center rounded-full border bg-card px-2 py-0.5">
          <StatusLabel status={run.status} raw={run.rawStatus} />
        </span>
        <span className="text-xs text-muted-foreground" title={formatDateTime(started)}>
          {relativeTime(started, now)}
        </span>
      </div>
      <div className="flex items-center gap-2 text-xs text-muted-foreground">
        <span>{escapeText(run.trigger_type)}</span>
        {run.duration_ms !== null && <span>· {formatDuration(run.duration_ms)}</span>}
        {run.playground && <span>· playground</span>}
      </div>
    </li>
  );
}

function RunView({
  organizationId,
  workflowId,
  run,
  detail,
  detailFailed,
}: {
  organizationId: string;
  workflowId: string;
  run: ExecutionInfo;
  detail: ExecutionDetail | null;
  detailFailed: boolean;
}) {
  const definition = useRunDefinition(
    organizationId,
    workflowId,
    detail?.execution.workflow_version_id ?? run.workflow_version_id,
  );
  const steps = useMemo(() => detail?.steps ?? [], [detail]);
  const [picked, setPicked] = useState<{ runId: string; nodeId: string } | null>(null);
  // Until the user picks a node, the one that needs attention is shown.
  const selectedNodeId = picked?.runId === run.id ? picked.nodeId : attentionNode(steps);
  const onSelectNode = useCallback(
    (nodeId: string) => {
      setPicked({ runId: run.id, nodeId });
    },
    [run.id],
  );
  const step = selectedNodeId === null ? null : stepOf(steps, selectedNodeId);
  const execution = detail?.execution ?? run;

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center gap-x-4 gap-y-1 rounded-lg border bg-card p-3 shadow-sm">
        <StatusLabel status={execution.status} raw={execution.rawStatus} />
        <span className="text-sm text-muted-foreground">
          {formatDateTime(execution.started_at ?? execution.created_at)}
        </span>
        {execution.duration_ms !== null && (
          <span className="text-sm text-muted-foreground">
            {formatDuration(execution.duration_ms)}
          </span>
        )}
        {execution.failure_reason !== null && (
          <span className="text-sm text-red-700 dark:text-red-300">
            {escapeText(execution.failure_reason)}
          </span>
        )}
        <Link
          href={`/executions/${organizationId}/${run.id}`}
          className="ml-auto text-sm font-medium underline underline-offset-2"
        >
          Open full run
        </Link>
      </div>

      {detailFailed && (
        <p role="alert" className="text-sm text-destructive">
          The steps of this run could not be loaded
        </p>
      )}
      {definition.state === "loading" && (
        <p className="text-sm text-muted-foreground">Loading the workflow graph…</p>
      )}
      {definition.state === "error" && (
        <p className="rounded-lg border p-4 text-sm text-muted-foreground">
          The workflow graph for this run could not be loaded
        </p>
      )}
      {definition.state === "ready" && (
        <RunGraph
          definition={definition.graph}
          steps={steps}
          selectedNodeId={selectedNodeId}
          onSelectNode={onSelectNode}
        />
      )}

      {selectedNodeId === null ? (
        <p className="text-sm text-muted-foreground">
          Click a node to see its input, output and errors.
        </p>
      ) : step === null ? (
        <p className="rounded-lg border bg-card p-4 text-sm text-muted-foreground shadow-sm">
          This node did not run in this execution.
        </p>
      ) : (
        <ul aria-label="Selected step">
          <StepCard
            key={`${run.id}:${step.node_id}`}
            organizationId={organizationId}
            executionId={run.id}
            step={step}
            {...(definition.state === "ready"
              ? { label: nodeLabels(definition.graph)[step.node_id] ?? step.node_id }
              : {})}
            selected
          />
        </ul>
      )}
    </div>
  );
}

/**
 * The Executions tab of the editor: this workflow's runs on the left, the selected run drawn on
 * the graph on the right, with the selected node's Step below it.
 */
export function WorkflowRuns({
  organizationId,
  workflowId,
  pollIntervalMs = 3000,
}: {
  organizationId: string;
  workflowId: string;
  pollIntervalMs?: number;
}) {
  const [list, setList] = useState<ListState>({ kind: "loading" });
  const [attempt, setAttempt] = useState(0);
  const [loadingMore, setLoadingMore] = useState(false);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [detail, setDetail] = useState<{ id: string; value: ExecutionDetail | null } | null>(null);
  const [now, setNow] = useState(() => Date.now());
  const listRef = useRef<ListState>(list);
  useEffect(() => {
    listRef.current = list;
  }, [list]);

  // --- the list ------------------------------------------------------------------------------
  useEffect(() => {
    const guard = { cancelled: false };
    listExecutions(organizationId, { workflowId, cursor: null }).then(
      (page) => {
        if (guard.cancelled) return;
        const items = newestFirst(page.items);
        setList({ kind: "ready", items, cursor: page.next_cursor });
        setSelectedId((current) => current ?? items[0]?.id ?? null);
      },
      () => {
        if (!guard.cancelled) setList({ kind: "error" });
      },
    );
    return () => {
      guard.cancelled = true;
    };
  }, [organizationId, workflowId, attempt]);

  const refreshList = useCallback(async () => {
    try {
      const page = await listExecutions(organizationId, { workflowId, cursor: null });
      const current = listRef.current;
      const merged =
        current.kind === "ready"
          ? mergeFirstPage(current.items, current.cursor, page)
          : { items: newestFirst(page.items), cursor: page.next_cursor };
      setList({ kind: "ready", ...merged });
      setSelectedId((id) => id ?? merged.items[0]?.id ?? null);
    } catch {
      // A failed refresh keeps what is on screen; the next refresh tries again.
    }
  }, [organizationId, workflowId]);

  const loadMore = async () => {
    if (list.kind !== "ready" || list.cursor === null) return;
    setLoadingMore(true);
    try {
      const page = await listExecutions(organizationId, { workflowId, cursor: list.cursor });
      setList((current) => {
        if (current.kind !== "ready") return current;
        const seen = new Set(current.items.map((r) => r.id));
        return {
          kind: "ready",
          items: [...current.items, ...page.items.filter((r) => !seen.has(r.id))],
          cursor: page.next_cursor,
        };
      });
    } catch {
      // The button stays, so the user can try again.
    } finally {
      setLoadingMore(false);
    }
  };

  // --- the selected run ----------------------------------------------------------------------
  const selectedRef = useRef<string | null>(selectedId);
  useEffect(() => {
    selectedRef.current = selectedId;
  }, [selectedId]);

  // A late answer for a run that is no longer selected is dropped.
  const loadDetail = useCallback(
    async (id: string) => {
      try {
        const value = await getExecutionDetail(organizationId, id);
        if (selectedRef.current === id) setDetail({ id, value });
      } catch {
        if (selectedRef.current === id) setDetail({ id, value: null });
      }
    },
    [organizationId],
  );

  useEffect(() => {
    if (selectedId === null) return;
    const guard = { cancelled: false };
    getExecutionDetail(organizationId, selectedId).then(
      (value) => {
        if (!guard.cancelled) setDetail({ id: selectedId, value });
      },
      () => {
        if (!guard.cancelled) setDetail({ id: selectedId, value: null });
      },
    );
    return () => {
      guard.cancelled = true;
    };
  }, [organizationId, selectedId]);

  const items = list.kind === "ready" ? list.items : [];
  const selectedRun = items.find((r) => r.id === selectedId) ?? null;
  const currentDetail = detail !== null && detail.id === selectedId ? detail : null;

  // --- keeping running runs current ----------------------------------------------------------
  const listLive = items.some((r) => isLive(r.rawStatus));
  const detailLive =
    currentDetail?.value !== null &&
    currentDetail?.value !== undefined &&
    isLive(currentDetail.value.execution.rawStatus);
  const polling = listLive || detailLive;
  useEffect(() => {
    if (!polling) return;
    const timer = setInterval(() => {
      void refreshList();
      const id = selectedRef.current;
      if (id !== null) void loadDetail(id);
    }, pollIntervalMs);
    return () => {
      clearInterval(timer);
    };
  }, [polling, pollIntervalMs, refreshList, loadDetail]);

  // Relative times move on once a minute.
  useEffect(() => {
    const timer = setInterval(() => {
      setNow(Date.now());
    }, 60_000);
    return () => {
      clearInterval(timer);
    };
  }, []);

  const moveFocus = (target: HTMLElement, delta: 1 | -1) => {
    const options = Array.from(
      target.parentElement?.querySelectorAll<HTMLElement>('[role="option"]') ?? [],
    );
    options[options.indexOf(target) + delta]?.focus();
  };

  return (
    <div className="flex min-h-0 flex-1" data-testid="workflow-runs">
      <aside
        aria-label="Workflow runs"
        className="flex w-72 shrink-0 flex-col border-r bg-background"
      >
        <div className="flex items-center justify-between border-b px-3 py-2">
          <h2 className="text-sm font-semibold">Runs</h2>
          <Button
            variant="ghost"
            size="sm"
            aria-label="Refresh runs"
            onClick={() => {
              void refreshList();
              if (selectedId !== null) void loadDetail(selectedId);
            }}
          >
            <RefreshCw aria-hidden="true" className="h-4 w-4" />
          </Button>
        </div>
        <div className="min-h-0 flex-1 overflow-y-auto">
          {list.kind === "loading" && (
            <p className="p-3 text-sm text-muted-foreground">Loading runs…</p>
          )}
          {list.kind === "error" && (
            <div className="space-y-2 p-3">
              <p role="alert" className="text-sm text-destructive">
                The runs could not be loaded
              </p>
              <Button
                variant="outline"
                size="sm"
                onClick={() => {
                  setList({ kind: "loading" });
                  setAttempt((n) => n + 1);
                }}
              >
                Try again
              </Button>
            </div>
          )}
          {list.kind === "ready" && items.length === 0 && (
            <p className="p-3 text-sm text-muted-foreground">No runs yet — click Test run</p>
          )}
          {items.length > 0 && (
            <ul role="listbox" aria-label="Runs">
              {items.map((run) => (
                <RunListItem
                  key={run.id}
                  run={run}
                  now={now}
                  selected={run.id === selectedId}
                  onSelect={() => {
                    setSelectedId(run.id);
                  }}
                  onMove={moveFocus}
                />
              ))}
            </ul>
          )}
          {list.kind === "ready" && list.cursor !== null && (
            <div className="p-3">
              <Button
                variant="outline"
                size="sm"
                className="w-full"
                disabled={loadingMore}
                onClick={() => void loadMore()}
              >
                Load more
              </Button>
            </div>
          )}
        </div>
      </aside>
      <section aria-label="Selected run" className="min-w-0 flex-1 overflow-y-auto p-4">
        {selectedRun === null ? (
          list.kind === "ready" && (
            <p className="text-sm text-muted-foreground">
              {items.length === 0
                ? "Runs of this workflow appear here."
                : "Select a run to see it on the graph."}
            </p>
          )
        ) : (
          <RunView
            organizationId={organizationId}
            workflowId={workflowId}
            run={selectedRun}
            detail={currentDetail?.value ?? null}
            detailFailed={currentDetail !== null && currentDetail.value === null}
          />
        )}
      </section>
    </div>
  );
}
