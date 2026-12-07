"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";

import { Button } from "@/components/ui/button";

import { ApiError, getExecutionDetail, listWorkflowNames, openStream } from "./api";
import { Inspector } from "./components/Inspector";
import { formatDateTime, formatDuration, formatTime } from "./components/format";
import { RunGraph, nodeLabels } from "./components/RunGraph";
import { RunAgain } from "./components/RunAgain";
import { RunReport } from "./components/RunReport";
import { StatusLabel } from "./components/StatusLabel";
import { Timeline, type TimelineHandle } from "./components/Timeline";
import { useRunDefinition } from "./components/useRunDefinition";
import { statusCounts, ThrottledAnnouncer } from "./model/announce";
import { LiveFollower, shouldFollow, type LiveStatus } from "./model/live";
import { escapeText } from "./model/payload";
import { UUID_RE, TERMINAL_EXECUTION, type ExecutionDetail } from "./model/schemas";
import { buildRows, createTimeline, stepsOf, type TimelineState } from "./model/timeline";

const STEP_CEILING = 1000;

type Load = { kind: "loading" } | { kind: "notfound" } | { kind: "error" } | { kind: "ready" };

export function ExecutionNotFound({
  organizationId,
  message = "This Execution does not exist or is not available to you.",
  title = "Execution not found",
}: {
  organizationId: string;
  message?: string;
  title?: string;
}) {
  return (
    <main className="mx-auto max-w-2xl space-y-3 p-6">
      <h1 className="text-2xl font-semibold">{title}</h1>
      <p className="text-sm text-muted-foreground">{message}</p>
      <Link href={`/executions/${organizationId}`} className="text-sm underline">
        Back to executions
      </Link>
    </main>
  );
}

function statusMap(state: TimelineState): Map<string, string> {
  return new Map(stepsOf(state).map((s) => [`${s.node_id}#${String(s.attempt)}`, s.rawStatus]));
}

export function ExecutionScreen({
  organizationId,
  executionId,
}: {
  organizationId: string;
  executionId: string;
}) {
  const router = useRouter();
  const valid = UUID_RE.test(organizationId) && UUID_RE.test(executionId);
  const [load, setLoad] = useState<Load>({ kind: valid ? "loading" : "notfound" });
  const [timeline, setTimeline] = useState<TimelineState | null>(null);
  const [stepsTotal, setStepsTotal] = useState(0);
  const [attempt, setAttempt] = useState(0);
  const [started, setStarted] = useState(0);
  const [workflows, setWorkflows] = useState<Map<string, string>>(new Map());
  const [live, setLive] = useState<{ status: LiveStatus; retryAt: number | null }>({
    status: "idle",
    retryAt: null,
  });
  const [now, setNow] = useState(() => Date.now());
  const [expanded, setExpanded] = useState<Set<string>>(new Set());
  const [openKey, setOpenKey] = useState<string | null>(null);
  const [announcement, setAnnouncement] = useState("");
  const [dropped, setDropped] = useState(0);
  const timelineRef = useRef<TimelineHandle>(null);
  const follower = useRef<LiveFollower | null>(null);
  const initial = useRef<ExecutionDetail | null>(null);
  const [lastChange, setLastChange] = useState<number | null>(null);
  // Two-way selection between the run graph and the report; `from` decides what scrolls.
  const [picked, setPicked] = useState<{ nodeId: string; from: "graph" | "report" } | null>(null);
  const graphRef = useRef<HTMLElement>(null);
  const definition = useRunDefinition(
    organizationId,
    timeline?.execution.workflow_id ?? null,
    timeline?.execution.workflow_version_id ?? null,
  );
  const pickFromGraph = useCallback((nodeId: string) => {
    setPicked({ nodeId, from: "graph" });
  }, []);
  const pickFromReport = useCallback((nodeId: string) => {
    setPicked({ nodeId, from: "report" });
  }, []);
  const showOnGraph = useCallback((nodeId: string) => {
    setPicked({ nodeId, from: "report" });
    const graph = graphRef.current;
    if (graph && typeof graph.scrollIntoView === "function") {
      graph.scrollIntoView({ behavior: "smooth", block: "start" });
    }
  }, []);

  // --- history ---------------------------------------------------------------------------------
  useEffect(() => {
    if (!valid) return;
    const guard = { cancelled: false };
    getExecutionDetail(organizationId, executionId).then(
      (detail) => {
        if (guard.cancelled) return;
        initial.current = detail;
        setTimeline(createTimeline(detail));
        setStepsTotal(detail.steps_total);
        setLoad({ kind: "ready" });
        setLastChange(Date.now());
        setStarted((n) => n + 1);
      },
      (error: unknown) => {
        if (guard.cancelled) return;
        if (error instanceof ApiError && error.status === 401) router.replace("/login");
        else if (error instanceof ApiError && error.status === 404) setLoad({ kind: "notfound" });
        else setLoad({ kind: "error" });
      },
    );
    return () => {
      guard.cancelled = true;
    };
  }, [organizationId, executionId, valid, attempt, router]);

  useEffect(() => {
    if (!valid) return;
    listWorkflowNames(organizationId).then(setWorkflows, () => undefined);
  }, [organizationId, valid]);

  // --- live updates ----------------------------------------------------------------------------
  useEffect(() => {
    const first = initial.current;
    if (started === 0 || first === null || !shouldFollow(first.execution)) return;
    let previous = statusMap(createTimeline(first));
    let previousExecution = first.execution.rawStatus;
    const announcer = new ThrottledAnnouncer((sentence) => {
      setAnnouncement(sentence);
    }, 2000);
    const flush = setInterval(() => {
      announcer.flushDue(Date.now());
    }, 500);
    const abortableSleep = (ms: number, signal: AbortSignal) =>
      new Promise<void>((resolve) => {
        const timer = setTimeout(resolve, ms);
        signal.addEventListener(
          "abort",
          () => {
            clearTimeout(timer);
            resolve();
          },
          { once: true },
        );
      });
    const instance = new LiveFollower({
      openStream: (lastEventId, signal) =>
        openStream(organizationId, executionId, lastEventId, signal),
      fetchDetail: async () => {
        const detail = await getExecutionDetail(organizationId, executionId);
        setStepsTotal(detail.steps_total);
        return detail;
      },
      sleep: abortableSleep,
      initial: createTimeline(first),
      onChange: (state, status, retryIn) => {
        setTimeline(state);
        setLive({ status, retryAt: retryIn === null ? null : Date.now() + retryIn });
        setDropped(instance.droppedFrames);
        const next = statusMap(state);
        const counts = statusCounts(previous, next);
        if (Object.keys(counts).length > 0) {
          setLastChange(Date.now());
          announcer.offer(counts, Date.now());
        }
        previous = next;
        if (state.execution.rawStatus !== previousExecution) {
          previousExecution = state.execution.rawStatus;
          if (TERMINAL_EXECUTION.includes(state.execution.rawStatus)) {
            setAnnouncement(`Execution ${state.execution.rawStatus.toLowerCase()}`);
          }
        }
        if (status === "unauthorized") router.replace("/login");
      },
    });
    follower.current = instance;
    void instance.start();
    return () => {
      instance.stop();
      clearInterval(flush);
      follower.current = null;
    };
  }, [started, organizationId, executionId, router]);

  // A running Step's duration and the reconnect countdown tick once a second.
  const active =
    timeline !== null &&
    (!TERMINAL_EXECUTION.includes(timeline.execution.rawStatus) || live.retryAt !== null);
  useEffect(() => {
    if (!active) return;
    const timer = setInterval(() => {
      setNow(Date.now());
    }, 1000);
    return () => {
      clearInterval(timer);
    };
  }, [active]);

  const rows = useMemo(
    () => (timeline === null ? [] : buildRows(timeline, { expanded, now })),
    [timeline, expanded, now],
  );
  // Escape closes the inspector and returns focus to its row, wherever focus is on the page.
  useEffect(() => {
    if (openKey === null) return;
    const key = openKey;
    const onKey = (event: KeyboardEvent) => {
      if (event.key !== "Escape" || event.defaultPrevented) return;
      setOpenKey(null);
      setTimeout(() => timelineRef.current?.focusKey(key), 0);
    };
    window.addEventListener("keydown", onKey);
    return () => {
      window.removeEventListener("keydown", onKey);
    };
  }, [openKey]);

  const toggle = useCallback((key: string) => {
    setExpanded((prev) => {
      const next = new Set(prev);
      if (!next.delete(key)) next.add(key);
      return next;
    });
  }, []);

  if (load.kind === "notfound") return <ExecutionNotFound organizationId={organizationId} />;
  if (live.status === "denied") {
    return (
      <ExecutionNotFound
        organizationId={organizationId}
        title="You no longer have access"
        message="Your access to this Execution changed while you were watching it."
      />
    );
  }
  if (load.kind === "loading" || (timeline === null && load.kind !== "error")) {
    return <p className="p-6 text-sm text-muted-foreground">Loading Execution…</p>;
  }
  if (load.kind === "error" || timeline === null) {
    return (
      <main className="mx-auto max-w-2xl space-y-3 p-6">
        <p role="alert" className="text-sm text-destructive">
          The Execution could not be loaded
        </p>
        <Button
          variant="outline"
          size="sm"
          onClick={() => {
            setLoad({ kind: "loading" });
            setAttempt((n) => n + 1);
          }}
        >
          Try again
        </Button>
      </main>
    );
  }

  const execution = timeline.execution;
  const steps = stepsOf(timeline);
  const openNode = openKey?.startsWith("node:") ? openKey.slice(5) : null;
  const openAttempts = openNode === null ? [] : steps.filter((s) => s.node_id === openNode);
  const usage = execution.usage;
  const workflowName = workflows.get(execution.workflow_id);
  const interrupted = live.status === "interrupted" || live.status === "paused";
  const seconds = live.retryAt === null ? 0 : Math.max(0, Math.ceil((live.retryAt - now) / 1000));

  return (
    <main className="mx-auto max-w-[96rem] space-y-4 p-4">
      <div>
        <Link href={`/executions/${organizationId}`} className="text-sm underline">
          Back to executions
        </Link>
      </div>

      <section
        aria-label="Execution summary"
        className="space-y-2 rounded-lg border bg-card p-4 shadow-sm"
      >
        <div className="flex flex-wrap items-center gap-3">
          <h1 className="text-xl font-semibold">Execution</h1>
          <StatusLabel status={execution.status} raw={execution.rawStatus} />
          {execution.playground && (
            <span className="rounded-full border border-violet-600 px-2 py-0.5 text-xs font-semibold text-violet-700 dark:text-violet-300">
              playground
            </span>
          )}
          <RunAgain organizationId={organizationId} execution={execution} />
        </div>
        {execution.failure_reason !== null && (
          <p className="text-sm text-red-700 dark:text-red-300">
            {escapeText(execution.failure_reason)}
          </p>
        )}
        <dl className="flex flex-wrap gap-x-6 gap-y-1 text-sm">
          <div>
            <dt className="inline text-muted-foreground">Workflow </dt>
            <dd className="inline">
              {workflowName !== undefined
                ? escapeText(workflowName)
                : execution.workflow_id.slice(0, 8)}
            </dd>
          </div>
          <div>
            <dt className="inline text-muted-foreground">Version </dt>
            <dd className="inline font-mono">{execution.workflow_version_id.slice(0, 8)}</dd>
          </div>
          <div>
            <dt className="inline text-muted-foreground">Trigger </dt>
            <dd className="inline">{escapeText(execution.trigger_type)}</dd>
          </div>
          {execution.started_at !== null && (
            <div>
              <dt className="inline text-muted-foreground">Started </dt>
              <dd className="inline">{formatDateTime(execution.started_at)}</dd>
            </div>
          )}
          {execution.duration_ms !== null && (
            <div>
              <dt className="inline text-muted-foreground">Duration </dt>
              <dd className="inline">{formatDuration(execution.duration_ms)}</dd>
            </div>
          )}
          {execution.trace_id !== null && (
            <div>
              <dt className="inline text-muted-foreground">Trace </dt>
              <dd className="inline font-mono">{escapeText(execution.trace_id)}</dd>
            </div>
          )}
          {usage !== null && (
            <div>
              <dt className="inline text-muted-foreground">Usage </dt>
              <dd className="inline">
                <span>{String(usage.total_tokens)} tokens</span>
                {usage.estimated_cost_usd !== null && (
                  <span>
                    {", "}${usage.estimated_cost_usd}
                    {usage.cost_complete ? "" : " (partial)"}
                  </span>
                )}
              </dd>
            </div>
          )}
        </dl>
      </section>

      {interrupted && (
        <div
          role="status"
          aria-label="Live connection"
          className="rounded-md border border-amber-600 p-2 text-sm"
        >
          {live.status === "paused" ? (
            <span>
              Live updates paused.{" "}
              <Button
                variant="outline"
                size="sm"
                onClick={() => {
                  void follower.current?.retry();
                }}
              >
                Retry
              </Button>
            </span>
          ) : (
            <span>
              Live updates interrupted, reconnecting
              {seconds > 0 ? ` in ${String(seconds)}s` : ""}...
            </span>
          )}
        </div>
      )}
      {timeline.recovered && live.status !== "idle" && (
        <p className="text-xs text-muted-foreground">
          Caught up{dropped > 0 ? ". Some updates could not be shown" : ""}
        </p>
      )}
      <div role="status" aria-label="Live updates" aria-live="polite" className="sr-only">
        {announcement}
      </div>

      {stepsTotal > STEP_CEILING && (
        <p className="text-sm text-muted-foreground">
          Showing {String(STEP_CEILING)} of {String(stepsTotal)} Steps
        </p>
      )}

      {definition.state === "ready" && (
        <RunGraph
          ref={graphRef}
          className="scroll-mt-4"
          definition={definition.graph}
          steps={steps}
          selectedNodeId={picked?.nodeId ?? null}
          onSelectNode={pickFromGraph}
        />
      )}
      {definition.state === "loading" && (
        <p className="text-sm text-muted-foreground">Loading the workflow graph…</p>
      )}
      {definition.state === "error" && (
        <p className="rounded-lg border p-4 text-sm text-muted-foreground">
          The workflow graph for this run could not be loaded
        </p>
      )}

      <RunReport
        organizationId={organizationId}
        executionId={executionId}
        steps={steps}
        {...(definition.state === "ready" ? { nodeLabels: nodeLabels(definition.graph) } : {})}
        selectedNodeId={picked?.nodeId ?? null}
        scrollToSelected={picked?.from === "graph"}
        onSelectNode={pickFromReport}
        {...(definition.state === "ready" ? { onShowOnGraph: showOnGraph } : {})}
      />

      <h2 className="pt-2 text-lg font-semibold tracking-tight">Timeline</h2>
      <div
        className={`grid gap-4 ${openNode !== null ? "lg:grid-cols-[minmax(0,1fr)_28rem]" : ""}`}
      >
        <div className="min-w-0 space-y-2">
          {rows.length === 0 ? (
            <p className="rounded-md border p-4 text-sm text-muted-foreground">
              {execution.status === "PENDING"
                ? "Waiting to start"
                : "This Execution recorded no Steps"}
            </p>
          ) : (
            <Timeline
              ref={timelineRef}
              rows={rows}
              now={now}
              selectedKey={openKey}
              lastUpdated={
                interrupted && lastChange !== null
                  ? formatTime(new Date(lastChange).toISOString())
                  : null
              }
              onOpen={(row) => {
                setOpenKey(`node:${row.nodeId}`);
              }}
              onToggle={toggle}
            />
          )}
        </div>
        {openNode !== null && openAttempts.length > 0 && (
          <div>
            <Inspector
              key={openNode}
              organizationId={organizationId}
              executionId={executionId}
              nodeId={openNode}
              attempts={openAttempts}
              liveLogs={timeline.logs.filter((l) => l.node_id === openNode)}
              logsDropped={timeline.logsDropped}
              onClose={() => {
                const key = openKey;
                setOpenKey(null);
                if (key !== null) setTimeout(() => timelineRef.current?.focusKey(key), 0);
              }}
            />
          </div>
        )}
      </div>
    </main>
  );
}
