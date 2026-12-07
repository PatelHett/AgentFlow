/** The usage dashboard's reads, through the BFF. Metadata and aggregates only (no payloads). */
import { apiFetch, ApiError } from "@/lib/apiClient";

import type { Range } from "./model/period";

export { ApiError };

export class UnexpectedResponse extends Error {}

export interface InsightRange {
  since: string;
  until: string;
  bucket: "hour" | "day";
  workflow_id: string | null;
}

export interface Kpi {
  value: number | null;
  previous: number | null;
}

export interface Overview {
  range: InsightRange;
  kpis: {
    runs: Kpi;
    success_rate: Kpi;
    failed: Kpi;
    p50_duration_ms: Kpi;
    p95_duration_ms: Kpi;
    total_tokens: Kpi;
    estimated_cost_usd: { value: string; previous: string; complete: boolean };
    approvals_waiting: number;
  };
  series: {
    start: string;
    completed: number;
    failed: number;
    other: number;
    total_tokens: number;
    estimated_cost_usd: string;
  }[];
  triggers: { trigger_type: string; runs: number }[];
}

export interface WorkflowRow {
  workflow_id: string;
  name: string;
  archived: boolean;
  runs: number;
  failures: number;
  success_rate: number | null;
  p50_duration_ms: number | null;
  p95_duration_ms: number | null;
  prompt_tokens: number;
  completion_tokens: number;
  total_tokens: number;
  estimated_cost_usd: string;
  cost_complete: boolean;
  last_run_at: string;
  last_run_status: string;
  sparkline: number[];
}

export interface WorkflowsInsight {
  range: InsightRange;
  items: WorkflowRow[];
}

export interface UsageRow {
  steps: number;
  llm_calls: number;
  prompt_tokens: number;
  completion_tokens: number;
  total_tokens: number;
  estimated_cost_usd: string;
  cost_complete: boolean;
  cost_share: number | null;
  avg_latency_ms: number | null;
}

export interface ModelsInsight {
  range: InsightRange;
  models: (UsageRow & { model: string })[];
  agents: (UsageRow & { agent_id: string; agent_name: string })[];
}

export interface StepMeasures {
  runs: number;
  failures: number;
  failure_rate: number;
  retries: number;
  p50_duration_ms: number | null;
  p95_duration_ms: number | null;
}

export interface NodeRow extends StepMeasures {
  workflow_id: string;
  workflow_name: string;
  node_id: string;
  node_type: string;
}

export interface StepsInsight {
  range: InsightRange;
  nodes: NodeRow[];
  node_types: (StepMeasures & { node_type: string })[];
  slowest: NodeRow[];
  failing: NodeRow[];
}

export interface FailureGroup {
  reason: string;
  count: number;
  first_seen: string;
  last_seen: string;
  workflows: { workflow_id: string; name: string }[];
  example_execution_ids: string[];
}

export interface FailuresInsight {
  range: InsightRange;
  groups: FailureGroup[];
  trend: { start: string; failed: number; finished: number; failure_rate: number | null }[];
}

export interface ApprovalCounts {
  total: number;
  pending: number;
  approved: number;
  rejected: number;
  expired: number;
  median_decision_ms: number | null;
}

export interface ApprovalsInsight {
  range: InsightRange;
  totals: ApprovalCounts;
  by_workflow: (ApprovalCounts & { workflow_id: string; name: string })[];
  by_tool: (ApprovalCounts & { tool_name: string | null })[];
}

export interface InsightViews {
  overview: Overview;
  workflows: WorkflowsInsight;
  models: ModelsInsight;
  steps: StepsInsight;
  failures: FailuresInsight;
  approvals: ApprovalsInsight;
}

export type View = keyof InsightViews;

/** The list fields each view must carry; anything else is an unexpected response. */
const LISTS: Record<View, string[]> = {
  overview: ["series", "triggers"],
  workflows: ["items"],
  models: ["models", "agents"],
  steps: ["nodes", "node_types", "slowest", "failing"],
  failures: ["groups", "trend"],
  approvals: ["by_workflow", "by_tool"],
};

export async function getInsight<V extends View>(
  organizationId: string,
  view: V,
  range: Range,
  workflowId: string,
): Promise<InsightViews[V]> {
  const query = new URLSearchParams({ from: range.from, to: range.to });
  if (workflowId) query.set("workflow_id", workflowId);
  const body = await apiFetch<unknown>(
    `/organizations/${organizationId}/insights/${view}?${query.toString()}`,
  );
  if (
    typeof body !== "object" ||
    body === null ||
    !LISTS[view].every((key) => Array.isArray((body as Record<string, unknown>)[key]))
  ) {
    throw new UnexpectedResponse("unexpected response");
  }
  return body as InsightViews[V];
}

export type InsightsApi = typeof getInsight;
