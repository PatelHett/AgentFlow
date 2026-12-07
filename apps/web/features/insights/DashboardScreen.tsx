"use client";

import { RefreshCw } from "lucide-react";
import { useRouter } from "next/navigation";
import { useEffect, useState, type ReactNode } from "react";

import { Alert } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Page } from "@/components/ui/page";
import { PageHeader } from "@/components/ui/page-header";
import { Skeleton } from "@/components/ui/skeleton";
import { escapeText } from "@/features/executions/model/payload";
import { cn } from "@/lib/utils";

import type { getInsight } from "./api";
import { ApiError, type InsightViews, type View } from "./api";
import {
  ApprovalsView,
  FailuresView,
  ModelsView,
  OverviewView,
  StepsView,
  WorkflowDrill,
  WorkflowsView,
} from "./components/views";
import {
  MAX_DAYS,
  PERIODS,
  TABS,
  parseState,
  resolveRange,
  stateToQuery,
  type DashboardState,
  type Period,
  type Range,
  type Tab,
} from "./model/period";

const PERIOD_LABELS: Record<Period, string> = {
  today: "Today",
  "7d": "7 days",
  "30d": "30 days",
  "90d": "90 days",
  custom: "Custom",
};

const TAB_LABELS: Record<Tab, string> = {
  overview: "Overview",
  workflows: "Workflows",
  models: "Agents & models",
  steps: "Steps",
  failures: "Failures",
  approvals: "Approvals",
};

export interface DashboardApi {
  insight: typeof getInsight;
  /** Workflow names for the filter (deleted ones too). A failure only empties the list. */
  workflowNames: (organizationId: string) => Promise<Map<string, string>>;
}

type Loaded<T> =
  | { status: "idle" | "loading" }
  | { status: "ready"; data: T }
  | { status: "error"; error: unknown };

/** One view's data for the current range and workflow; reloads whenever any of them change. */
function useInsight<V extends View>(
  api: DashboardApi,
  organizationId: string,
  view: V | null,
  range: Range | null,
  workflowId: string,
  attempt: number,
): Loaded<InsightViews[V]> {
  const key =
    view && range ? [view, range.from, range.to, workflowId, String(attempt)].join("|") : null;
  const [result, setResult] = useState<
    { key: string; data: InsightViews[V] } | { key: string; error: unknown } | null
  >(null);

  useEffect(() => {
    if (key === null || view === null || range === null) return;
    const live = { cancelled: false };
    api.insight(organizationId, view, range, workflowId).then(
      (data) => {
        if (!live.cancelled) setResult({ key, data });
      },
      (error: unknown) => {
        if (!live.cancelled) setResult({ key, error });
      },
    );
    return () => {
      live.cancelled = true;
    };
  }, [api, organizationId, view, range, workflowId, key]);

  if (key === null) return { status: "idle" };
  if (result?.key !== key) return { status: "loading" };
  return "data" in result
    ? { status: "ready", data: result.data }
    : { status: "error", error: result.error };
}

function LoadingPanel() {
  return (
    <div aria-busy="true" className="space-y-6">
      <span className="sr-only">Loading the dashboard</span>
      <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
        {Array.from({ length: 4 }, (_, i) => (
          <Skeleton key={i} className="h-24 rounded-xl" />
        ))}
      </div>
      <Skeleton className="h-64 rounded-xl" />
    </div>
  );
}

function problem(error: unknown): string {
  if (error instanceof ApiError && error.status === 403) {
    return "You do not have access to this organization's runs.";
  }
  if (error instanceof ApiError && error.status === 422) {
    return "That period cannot be shown. Choose a range of at most 400 days.";
  }
  return "Check your connection. If it keeps happening, the API may be down.";
}

export function DashboardScreen({
  organizationId,
  initialQuery = "",
  api,
  now = () => new Date(),
}: {
  organizationId: string;
  initialQuery?: string;
  api: DashboardApi;
  now?: () => Date;
}) {
  const router = useRouter();
  const [{ state, range }, setView] = useState(() => {
    const parsed = parseState(new URLSearchParams(initialQuery));
    return { state: parsed, range: resolveRange(parsed, now()) };
  });
  const [attempt, setAttempt] = useState(0);
  const [names, setNames] = useState<Map<string, string>>(new Map());

  useEffect(() => {
    api.workflowNames(organizationId).then(setNames, () => undefined);
  }, [api, organizationId]);

  const update = (next: DashboardState) => {
    setView({ state: next, range: resolveRange(next, now()) });
    const query = stateToQuery(next);
    router.replace(`/dashboard${query ? `?${query}` : ""}`, { scroll: false });
  };

  const drill = state.tab === "workflows" && state.workflowId !== "";
  const mainView: View = drill ? "overview" : state.tab;
  const main = useInsight(api, organizationId, mainView, range, state.workflowId, attempt);
  const drillSteps = useInsight(
    api,
    organizationId,
    drill ? "steps" : null,
    range,
    state.workflowId,
    attempt,
  );

  useEffect(() => {
    const failed = [main, drillSteps].find((r) => r.status === "error");
    if (
      failed?.status === "error" &&
      failed.error instanceof ApiError &&
      failed.error.status === 401
    ) {
      router.replace("/login");
    }
  }, [main, drillSteps, router]);

  const refresh = () => {
    setView({ state, range: resolveRange(state, now()) });
    setAttempt((n) => n + 1);
  };

  let body: ReactNode;
  const failure = [main, drillSteps].find((r) => r.status === "error");
  if (range === null) {
    body = (
      <Alert tone="info" title="Choose the days to show">
        Pick a start and an end date. The end cannot be before the start, and the range can be at
        most {MAX_DAYS} days.
      </Alert>
    );
  } else if (failure?.status === "error") {
    body = (
      <Alert
        tone="danger"
        title="The dashboard could not be loaded"
        action={
          <Button size="sm" variant="outline" onClick={refresh}>
            Try again
          </Button>
        }
      >
        {problem(failure.error)}
      </Alert>
    );
  } else if (main.status !== "ready" || (drill && drillSteps.status !== "ready")) {
    body = <LoadingPanel />;
  } else {
    body = renderView(main.data);
  }

  function renderView(data: InsightViews[View]): ReactNode {
    if (drill && drillSteps.status === "ready") {
      return (
        <WorkflowDrill
          name={names.get(state.workflowId) ?? "Workflow"}
          overview={data as InsightViews["overview"]}
          steps={drillSteps.data}
          onBack={() => {
            update({ ...state, workflowId: "" });
          }}
        />
      );
    }
    switch (state.tab) {
      case "overview":
        return <OverviewView data={data as InsightViews["overview"]} />;
      case "workflows":
        return (
          <WorkflowsView
            data={data as InsightViews["workflows"]}
            onOpen={(workflowId) => {
              update({ ...state, workflowId });
            }}
          />
        );
      case "models":
        return <ModelsView data={data as InsightViews["models"]} />;
      case "steps":
        return <StepsView data={data as InsightViews["steps"]} />;
      case "failures":
        return (
          <FailuresView data={data as InsightViews["failures"]} organizationId={organizationId} />
        );
      case "approvals":
        return <ApprovalsView data={data as InsightViews["approvals"]} />;
    }
  }

  return (
    <Page width="wide">
      <PageHeader
        title="Dashboard"
        description="How your workflows ran: volume, reliability, speed, token use and cost. Built from run metadata only, never from run inputs or outputs."
        actions={
          <Button variant="outline" onClick={refresh} disabled={range === null}>
            <RefreshCw aria-hidden="true" />
            Refresh
          </Button>
        }
      />

      <div className="flex flex-wrap items-end gap-4 rounded-xl border bg-card p-4 shadow-sm">
        <div className="space-y-1.5 text-sm">
          <span id="period-label" className="block font-medium">
            Period
          </span>
          <div
            role="group"
            aria-labelledby="period-label"
            className="inline-flex flex-wrap rounded-lg border bg-muted/40 p-1"
          >
            {PERIODS.map((p) => (
              <button
                key={p}
                type="button"
                aria-pressed={state.period === p}
                onClick={() => {
                  update({ ...state, period: p });
                }}
                className={cn(
                  "rounded-md px-3 py-1 text-sm",
                  state.period === p
                    ? "bg-background font-medium shadow-sm ring-1 ring-border"
                    : "text-muted-foreground hover:text-foreground",
                )}
              >
                {PERIOD_LABELS[p]}
              </button>
            ))}
          </div>
        </div>
        {state.period === "custom" && (
          <>
            <label className="space-y-1.5 text-sm">
              <span className="block font-medium">From</span>
              <Input
                type="date"
                value={state.from}
                max={state.to || undefined}
                onChange={(event) => {
                  update({ ...state, from: event.target.value });
                }}
              />
            </label>
            <label className="space-y-1.5 text-sm">
              <span className="block font-medium">To</span>
              <Input
                type="date"
                value={state.to}
                min={state.from || undefined}
                onChange={(event) => {
                  update({ ...state, to: event.target.value });
                }}
              />
            </label>
          </>
        )}
        <label className="space-y-1.5 text-sm">
          <span className="block font-medium">Workflow</span>
          <select
            value={state.workflowId}
            onChange={(event) => {
              update({ ...state, workflowId: event.target.value });
            }}
            className="select-field"
          >
            <option value="">All workflows</option>
            {state.workflowId && !names.has(state.workflowId) && (
              <option value={state.workflowId}>Selected workflow</option>
            )}
            {[...names.entries()].map(([id, name]) => (
              <option key={id} value={id}>
                {escapeText(name)}
              </option>
            ))}
          </select>
        </label>
      </div>

      <div role="tablist" aria-label="Dashboard views" className="flex flex-wrap gap-1 border-b">
        {TABS.map((tab) => (
          <button
            key={tab}
            id={`dashboard-tab-${tab}`}
            type="button"
            role="tab"
            aria-selected={state.tab === tab}
            aria-controls="dashboard-panel"
            onClick={() => {
              update({ ...state, tab });
            }}
            className={cn(
              "-mb-px border-b-2 px-3 py-2 text-sm focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring",
              state.tab === tab
                ? "border-indigo-600 font-medium text-foreground dark:border-indigo-400"
                : "border-transparent text-muted-foreground hover:text-foreground",
            )}
          >
            {TAB_LABELS[tab]}
          </button>
        ))}
      </div>

      <div id="dashboard-panel" role="tabpanel" aria-labelledby={`dashboard-tab-${state.tab}`}>
        {body}
      </div>
    </Page>
  );
}
