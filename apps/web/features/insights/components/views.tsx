"use client";

/** The dashboard's tab bodies. All text from the API is shown as plain, escaped text. */
import Link from "next/link";
import type { ReactNode } from "react";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader } from "@/components/ui/card";
import { StatusLabel } from "@/features/executions/components/StatusLabel";
import { escapeText } from "@/features/executions/model/payload";
import { EXECUTION_STATUSES, type ExecutionStatus } from "@/features/executions/model/schemas";
import { formatRelative } from "@/lib/relativeTime";
import { cn } from "@/lib/utils";

import type {
  ApprovalCounts,
  ApprovalsInsight,
  FailuresInsight,
  InsightRange,
  ModelsInsight,
  NodeRow,
  Overview,
  StepMeasures,
  StepsInsight,
  UsageRow,
  WorkflowRow,
  WorkflowsInsight,
} from "../api";
import { change, DASH, formatCost, formatMs, formatPercent, formatTokens } from "../model/format";

import { LineChart, ShareBars, Sparkline, StackedBars } from "./charts";
import { DataTable, type Column } from "./DataTable";

// --- shared pieces -------------------------------------------------------------------------------

export function bucketLabel(iso: string, bucket: InsightRange["bucket"]): string {
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return "";
  return bucket === "hour"
    ? `${String(date.getUTCHours()).padStart(2, "0")}:00`
    : date.toLocaleDateString("en-US", { month: "short", day: "numeric", timeZone: "UTC" });
}

function ChartCard({
  title,
  description,
  children,
  className,
}: {
  title: string;
  description?: string;
  children: ReactNode;
  className?: string;
}) {
  const id = `chart-${title.toLowerCase().replace(/[^a-z0-9]+/g, "-")}`;
  return (
    <Card aria-labelledby={id} className={className}>
      <CardHeader id={id} title={title} description={description} />
      <CardContent className="pt-4">{children}</CardContent>
    </Card>
  );
}

const RUN_SEGMENTS = [
  { key: "completed", label: "Completed", className: "bg-emerald-500 dark:bg-emerald-400" },
  { key: "failed", label: "Failed", className: "bg-red-500 dark:bg-red-400" },
  { key: "other", label: "Other", className: "bg-slate-300 dark:bg-slate-600" },
] as const;

const asStatus = (raw: string): ExecutionStatus =>
  (EXECUTION_STATUSES as readonly string[]).includes(raw) ? (raw as ExecutionStatus) : "UNKNOWN";

function Partial({ complete }: { complete: boolean }) {
  return complete ? null : (
    <Badge tone="warning" title="Some calls used a model with no known price">
      partial
    </Badge>
  );
}

const cost = (value: string, complete: boolean) => (
  <span className="inline-flex items-center gap-1.5">
    {formatCost(value)}
    <Partial complete={complete} />
  </span>
);

/** One headline number with its change against the previous period. */
export function KpiTile({
  label,
  value,
  current,
  previous,
  upIsGood = true,
  extra,
}: {
  label: string;
  value: string;
  current?: number | null;
  previous?: number | null;
  upIsGood?: boolean;
  extra?: ReactNode;
}) {
  const delta = current !== undefined ? change(current, previous ?? null) : null;
  const good =
    delta === null || delta.direction === "flat" ? null : (delta.direction === "up") === upIsGood;
  return (
    <div className="rounded-xl border bg-card p-4 shadow-sm">
      <p className="text-xs font-medium text-muted-foreground">{label}</p>
      <p className="mt-1 flex items-center gap-2 text-2xl font-semibold tabular-nums">
        {value}
        {extra}
      </p>
      {delta && (
        <p
          className={cn(
            "mt-1 text-xs tabular-nums",
            good === null && "text-muted-foreground",
            good === true && "text-emerald-700 dark:text-emerald-400",
            good === false && "text-red-700 dark:text-red-400",
          )}
        >
          <span>{delta.text}</span>
          <span className="text-muted-foreground"> vs previous period</span>
        </p>
      )}
    </div>
  );
}

const num = (n: number | null) => (n === null ? DASH : formatTokens(n));

// --- overview ------------------------------------------------------------------------------------

export function OverviewView({ data, children }: { data: Overview; children?: ReactNode }) {
  const { kpis } = data;
  const labels = data.series.map((p) => bucketLabel(p.start, data.range.bucket));
  const unit = data.range.bucket === "hour" ? "hour (UTC)" : "day (UTC)";
  return (
    <div className="space-y-6">
      <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
        <KpiTile
          label="Runs"
          value={num(kpis.runs.value)}
          current={kpis.runs.value}
          previous={kpis.runs.previous}
        />
        <KpiTile
          label="Success rate"
          value={formatPercent(kpis.success_rate.value)}
          current={kpis.success_rate.value}
          previous={kpis.success_rate.previous}
        />
        <KpiTile
          label="Failed runs"
          value={num(kpis.failed.value)}
          current={kpis.failed.value}
          previous={kpis.failed.previous}
          upIsGood={false}
        />
        <KpiTile label="Approvals waiting" value={formatTokens(kpis.approvals_waiting)} />
        <KpiTile
          label="Median run time"
          value={formatMs(kpis.p50_duration_ms.value)}
          current={kpis.p50_duration_ms.value}
          previous={kpis.p50_duration_ms.previous}
          upIsGood={false}
        />
        <KpiTile
          label="p95 run time"
          value={formatMs(kpis.p95_duration_ms.value)}
          current={kpis.p95_duration_ms.value}
          previous={kpis.p95_duration_ms.previous}
          upIsGood={false}
        />
        <KpiTile
          label="Total tokens"
          value={num(kpis.total_tokens.value)}
          current={kpis.total_tokens.value}
          previous={kpis.total_tokens.previous}
          upIsGood={false}
        />
        <KpiTile
          label="Estimated cost"
          value={formatCost(kpis.estimated_cost_usd.value)}
          current={Number(kpis.estimated_cost_usd.value)}
          previous={Number(kpis.estimated_cost_usd.previous)}
          upIsGood={false}
          extra={<Partial complete={kpis.estimated_cost_usd.complete} />}
        />
      </div>

      <ChartCard title="Runs over time" description={`Runs started per ${unit}, by status.`}>
        <StackedBars
          title="Runs over time"
          labels={labels}
          segments={RUN_SEGMENTS}
          rows={data.series}
        />
      </ChartCard>

      <div className="grid gap-6 lg:grid-cols-2">
        <ChartCard
          title="Tokens over time"
          description={`Prompt and completion tokens per ${unit}.`}
        >
          <LineChart
            title="Tokens over time"
            labels={labels}
            values={data.series.map((p) => p.total_tokens)}
            format={formatTokens}
          />
        </ChartCard>
        <ChartCard title="Cost over time" description={`Estimated model cost per ${unit}.`}>
          <LineChart
            title="Cost over time"
            labels={labels}
            values={data.series.map((p) => Number(p.estimated_cost_usd))}
            format={(n) => formatCost(String(n))}
          />
        </ChartCard>
      </div>

      <ChartCard title="Runs by trigger" description="How the period's runs were started.">
        <ShareBars
          title="Runs by trigger"
          items={data.triggers.map((t) => ({ label: escapeText(t.trigger_type), value: t.runs }))}
          format={formatTokens}
        />
      </ChartCard>
      {children}
    </div>
  );
}

// --- workflows -----------------------------------------------------------------------------------

export function WorkflowsView({
  data,
  onOpen,
}: {
  data: WorkflowsInsight;
  onOpen: (workflowId: string) => void;
}) {
  const unit = data.range.bucket === "hour" ? "hour" : "day";
  const columns: Column<WorkflowRow>[] = [
    {
      key: "name",
      header: "Workflow",
      value: (w) => w.name,
      render: (w) => (
        <span className="inline-flex items-center gap-2">
          <button
            type="button"
            onClick={() => {
              onOpen(w.workflow_id);
            }}
            className="text-left font-medium text-indigo-700 hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring dark:text-indigo-400"
          >
            {escapeText(w.name)}
          </button>
          {w.archived && <Badge>deleted</Badge>}
        </span>
      ),
    },
    { key: "runs", header: "Runs", value: (w) => w.runs, numeric: true },
    {
      key: "success",
      header: "Success",
      value: (w) => w.success_rate,
      render: (w) => formatPercent(w.success_rate),
      numeric: true,
    },
    { key: "failures", header: "Failures", value: (w) => w.failures, numeric: true },
    {
      key: "p50",
      header: "Median",
      value: (w) => w.p50_duration_ms,
      render: (w) => formatMs(w.p50_duration_ms),
      numeric: true,
    },
    {
      key: "p95",
      header: "p95",
      value: (w) => w.p95_duration_ms,
      render: (w) => formatMs(w.p95_duration_ms),
      numeric: true,
    },
    {
      key: "tokens",
      header: "Tokens",
      value: (w) => w.total_tokens,
      render: (w) => formatTokens(w.total_tokens),
      numeric: true,
    },
    {
      key: "cost",
      header: "Cost (USD)",
      value: (w) => Number(w.estimated_cost_usd),
      render: (w) => cost(w.estimated_cost_usd, w.cost_complete),
      numeric: true,
    },
    {
      key: "last",
      header: "Last run",
      value: (w) => w.last_run_at,
      render: (w) => (
        <span className="inline-flex items-center gap-2 whitespace-nowrap text-xs">
          <StatusLabel status={asStatus(w.last_run_status)} />
          <span className="text-muted-foreground">{formatRelative(w.last_run_at)}</span>
        </span>
      ),
    },
    {
      key: "trend",
      header: `Runs per ${unit}`,
      value: (w) => w.sparkline.join(" "),
      render: (w) => <Sparkline label={`Runs per ${unit}`} values={w.sparkline} />,
      sortable: false,
    },
  ];
  return (
    <DataTable
      title="Workflows"
      filename="workflows"
      description="Open a workflow to see its charts and slowest steps."
      columns={columns}
      rows={data.items}
      rowKey={(w) => w.workflow_id}
      initialSort={{ key: "runs", direction: "desc" }}
    />
  );
}

export function WorkflowDrill({
  name,
  overview,
  steps,
  onBack,
}: {
  name: string;
  overview: Overview;
  steps: StepsInsight;
  onBack: () => void;
}) {
  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h2 className="text-lg font-semibold">{escapeText(name)}</h2>
        <Button variant="outline" size="sm" onClick={onBack}>
          All workflows
        </Button>
      </div>
      <OverviewView data={overview}>
        <NodeTable
          title="Slowest steps"
          filename="slowest-steps"
          rows={steps.slowest}
          sortKey="p95"
        />
      </OverviewView>
    </div>
  );
}

// --- agents and models ---------------------------------------------------------------------------

function usageColumns<T extends UsageRow>(): Column<T>[] {
  return [
    { key: "calls", header: "LLM calls", value: (r) => r.llm_calls, numeric: true },
    {
      key: "prompt",
      header: "Prompt tokens",
      value: (r) => r.prompt_tokens,
      render: (r) => formatTokens(r.prompt_tokens),
      numeric: true,
    },
    {
      key: "completion",
      header: "Completion tokens",
      value: (r) => r.completion_tokens,
      render: (r) => formatTokens(r.completion_tokens),
      numeric: true,
    },
    {
      key: "cost",
      header: "Cost (USD)",
      value: (r) => Number(r.estimated_cost_usd),
      render: (r) => cost(r.estimated_cost_usd, r.cost_complete),
      numeric: true,
    },
    {
      key: "share",
      header: "Cost share",
      value: (r) => r.cost_share,
      render: (r) => formatPercent(r.cost_share),
      numeric: true,
    },
    {
      key: "latency",
      header: "Avg latency",
      value: (r) => r.avg_latency_ms,
      render: (r) => formatMs(r.avg_latency_ms),
      numeric: true,
    },
  ];
}

export function ModelsView({ data }: { data: ModelsInsight }) {
  return (
    <div className="space-y-6">
      <ChartCard title="Share of cost by model" description="Estimated model cost in the period.">
        <ShareBars
          title="Share of cost by model"
          items={data.models.map((m) => ({
            label: escapeText(m.model),
            value: Number(m.estimated_cost_usd),
          }))}
          format={(n) => formatCost(String(n))}
        />
      </ChartCard>
      <DataTable
        title="Per model"
        filename="models"
        columns={[
          {
            key: "model",
            header: "Model",
            value: (m) => m.model,
            render: (m) => <span className="font-medium">{escapeText(m.model)}</span>,
          },
          ...usageColumns<ModelsInsight["models"][number]>(),
        ]}
        rows={data.models}
        rowKey={(m) => m.model}
        initialSort={{ key: "cost", direction: "desc" }}
      />
      <DataTable
        title="Per Agent"
        filename="agents"
        description="Steps that ran a published Agent version."
        columns={[
          {
            key: "agent",
            header: "Agent",
            value: (a) => a.agent_name,
            render: (a) => <span className="font-medium">{escapeText(a.agent_name)}</span>,
          },
          ...usageColumns<ModelsInsight["agents"][number]>(),
        ]}
        rows={data.agents}
        rowKey={(a) => a.agent_id}
        initialSort={{ key: "cost", direction: "desc" }}
      />
    </div>
  );
}

// --- steps ---------------------------------------------------------------------------------------

function measureColumns<T extends StepMeasures>(): Column<T>[] {
  return [
    { key: "runs", header: "Runs", value: (r) => r.runs, numeric: true },
    {
      key: "failure_rate",
      header: "Failure rate",
      value: (r) => r.failure_rate,
      render: (r) => formatPercent(r.failure_rate),
      numeric: true,
    },
    { key: "failures", header: "Failures", value: (r) => r.failures, numeric: true },
    { key: "retries", header: "Retries", value: (r) => r.retries, numeric: true },
    {
      key: "p50",
      header: "Median",
      value: (r) => r.p50_duration_ms,
      render: (r) => formatMs(r.p50_duration_ms),
      numeric: true,
    },
    {
      key: "p95",
      header: "p95",
      value: (r) => r.p95_duration_ms,
      render: (r) => formatMs(r.p95_duration_ms),
      numeric: true,
    },
  ];
}

function NodeTable({
  title,
  filename,
  rows,
  sortKey,
}: {
  title: string;
  filename: string;
  rows: NodeRow[];
  sortKey: string;
}) {
  return (
    <DataTable
      title={title}
      filename={filename}
      columns={[
        {
          key: "node",
          header: "Step",
          value: (n) => n.node_id,
          render: (n) => <code className="text-xs">{escapeText(n.node_id)}</code>,
        },
        {
          key: "type",
          header: "Type",
          value: (n) => n.node_type,
          render: (n) => escapeText(n.node_type),
        },
        {
          key: "workflow",
          header: "Workflow",
          value: (n) => n.workflow_name,
          render: (n) => escapeText(n.workflow_name),
        },
        ...measureColumns<NodeRow>(),
      ]}
      rows={rows}
      rowKey={(n) => `${n.workflow_id}/${n.node_id}`}
      initialSort={{ key: sortKey, direction: "desc" }}
    />
  );
}

export function StepsView({ data }: { data: StepsInsight }) {
  return (
    <div className="space-y-8">
      <div className="grid gap-8 xl:grid-cols-2">
        <NodeTable
          title="Top 10 slowest steps"
          filename="slowest-steps"
          rows={data.slowest}
          sortKey="p95"
        />
        <NodeTable
          title="Top 10 failing steps"
          filename="failing-steps"
          rows={data.failing}
          sortKey="failures"
        />
      </div>
      <DataTable
        title="Per node type"
        filename="node-types"
        columns={[
          {
            key: "type",
            header: "Node type",
            value: (t) => t.node_type,
            render: (t) => <span className="font-medium">{escapeText(t.node_type)}</span>,
          },
          ...measureColumns<StepsInsight["node_types"][number]>(),
        ]}
        rows={data.node_types}
        rowKey={(t) => t.node_type}
        initialSort={{ key: "runs", direction: "desc" }}
      />
      <NodeTable title="Per step" filename="steps" rows={data.nodes} sortKey="runs" />
    </div>
  );
}

// --- failures ------------------------------------------------------------------------------------

export function FailuresView({
  data,
  organizationId,
}: {
  data: FailuresInsight;
  organizationId: string;
}) {
  const labels = data.trend.map((p) => bucketLabel(p.start, data.range.bucket));
  const unit = data.range.bucket === "hour" ? "hour (UTC)" : "day (UTC)";
  return (
    <div className="space-y-6">
      <ChartCard title="Failure rate" description={`Failed runs out of finished runs per ${unit}.`}>
        <LineChart
          title="Failure rate"
          labels={labels}
          values={data.trend.map((p) => p.failure_rate ?? 0)}
          format={(n) => formatPercent(n)}
        />
      </ChartCard>
      <DataTable
        title="Failures by reason"
        filename="failures"
        description="Similar reasons are grouped: ids become <id> and numbers become #."
        columns={[
          {
            key: "reason",
            header: "Reason",
            value: (g) => g.reason,
            render: (g) => (
              <span className="block max-w-md whitespace-pre-wrap break-words font-mono text-xs">
                {escapeText(g.reason)}
              </span>
            ),
          },
          { key: "count", header: "Count", value: (g) => g.count, numeric: true },
          {
            key: "first",
            header: "First seen",
            value: (g) => g.first_seen,
            render: (g) => (
              <span className="whitespace-nowrap">{formatRelative(g.first_seen)}</span>
            ),
          },
          {
            key: "last",
            header: "Last seen",
            value: (g) => g.last_seen,
            render: (g) => <span className="whitespace-nowrap">{formatRelative(g.last_seen)}</span>,
          },
          {
            key: "workflows",
            header: "Workflows",
            value: (g) => g.workflows.map((w) => w.name).join("; "),
            render: (g) => g.workflows.map((w) => escapeText(w.name)).join(", "),
          },
          {
            key: "examples",
            header: "Example runs",
            value: (g) => g.example_execution_ids.join(" "),
            sortable: false,
            render: (g) => (
              <span className="flex flex-wrap gap-2">
                {g.example_execution_ids.map((id) => (
                  <Link
                    key={id}
                    href={`/executions/${organizationId}/${id}`}
                    className="font-mono text-xs text-indigo-700 hover:underline dark:text-indigo-400"
                    aria-label={`Open run ${id.slice(0, 8)}`}
                  >
                    {id.slice(0, 8)}
                  </Link>
                ))}
              </span>
            ),
          },
        ]}
        rows={data.groups}
        rowKey={(g) => g.reason}
        initialSort={{ key: "count", direction: "desc" }}
      />
    </div>
  );
}

// --- approvals -----------------------------------------------------------------------------------

function approvalColumns<T extends ApprovalCounts>(): Column<T>[] {
  return [
    { key: "total", header: "Total", value: (r) => r.total, numeric: true },
    { key: "pending", header: "Pending", value: (r) => r.pending, numeric: true },
    { key: "approved", header: "Approved", value: (r) => r.approved, numeric: true },
    { key: "rejected", header: "Rejected", value: (r) => r.rejected, numeric: true },
    { key: "expired", header: "Expired", value: (r) => r.expired, numeric: true },
    {
      key: "median",
      header: "Median decision",
      value: (r) => r.median_decision_ms,
      render: (r) => formatMs(r.median_decision_ms),
      numeric: true,
    },
  ];
}

export function ApprovalsView({ data }: { data: ApprovalsInsight }) {
  const t = data.totals;
  return (
    <div className="space-y-6">
      <div className="grid grid-cols-2 gap-3 md:grid-cols-5">
        <KpiTile label="Pending" value={formatTokens(t.pending)} />
        <KpiTile label="Approved" value={formatTokens(t.approved)} />
        <KpiTile label="Rejected" value={formatTokens(t.rejected)} />
        <KpiTile label="Expired" value={formatTokens(t.expired)} />
        <KpiTile label="Median time to decision" value={formatMs(t.median_decision_ms)} />
      </div>
      <DataTable
        title="Approvals per workflow"
        filename="approvals-by-workflow"
        columns={[
          {
            key: "name",
            header: "Workflow",
            value: (w) => w.name,
            render: (w) => <span className="font-medium">{escapeText(w.name)}</span>,
          },
          ...approvalColumns<ApprovalsInsight["by_workflow"][number]>(),
        ]}
        rows={data.by_workflow}
        rowKey={(w) => w.workflow_id}
        initialSort={{ key: "total", direction: "desc" }}
      />
      <DataTable
        title="Approvals per tool"
        filename="approvals-by-tool"
        description="Approval steps that are not tied to a tool call are listed as Approval step."
        columns={[
          {
            key: "tool",
            header: "Tool",
            value: (r) => r.tool_name ?? "Approval step",
            render: (r) =>
              r.tool_name === null ? (
                <span className="text-muted-foreground">Approval step</span>
              ) : (
                <code className="text-xs">{escapeText(r.tool_name)}</code>
              ),
          },
          ...approvalColumns<ApprovalsInsight["by_tool"][number]>(),
        ]}
        rows={data.by_tool}
        rowKey={(r) => r.tool_name ?? ""}
        initialSort={{ key: "total", direction: "desc" }}
      />
    </div>
  );
}
