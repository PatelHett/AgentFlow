import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { ApiError } from "@/lib/apiClient";

const router = vi.hoisted(() => ({ replace: vi.fn(), push: vi.fn() }));
vi.mock("next/navigation", () => ({ useRouter: () => router }));

import type { InsightViews, View } from "./api";
import { DashboardScreen, type DashboardApi } from "./DashboardScreen";

const ORG = "11111111-1111-4111-8111-111111111111";
const WF = "33333333-3333-4333-8333-333333333333";
const NOW = new Date(2030, 0, 10, 12, 0);
const RANGE = {
  since: "2030-01-03T12:00:00Z",
  until: "2030-01-10T12:00:00Z",
  bucket: "day" as const,
  workflow_id: null,
};
const days = ["2030-01-08T00:00:00Z", "2030-01-09T00:00:00Z", "2030-01-10T00:00:00Z"];

const FIXTURES: InsightViews = {
  overview: {
    range: RANGE,
    kpis: {
      runs: { value: 8, previous: 2 },
      success_rate: { value: 0.75, previous: 1 },
      failed: { value: 2, previous: 0 },
      p50_duration_ms: { value: 3000, previous: 3000 },
      p95_duration_ms: { value: 9000, previous: null },
      total_tokens: { value: 1200, previous: 1000 },
      estimated_cost_usd: { value: "0.012", previous: "0.01", complete: false },
      approvals_waiting: 3,
    },
    series: days.map((start, i) => ({
      start,
      completed: i + 1,
      failed: i === 2 ? 2 : 0,
      other: 0,
      total_tokens: 400,
      estimated_cost_usd: "0.004",
    })),
    triggers: [
      { trigger_type: "manual", runs: 6 },
      { trigger_type: "schedule", runs: 2 },
    ],
  },
  workflows: {
    range: RANGE,
    items: [
      {
        workflow_id: WF,
        name: "Digest",
        archived: false,
        runs: 2,
        failures: 1,
        success_rate: 0.5,
        p50_duration_ms: 3000,
        p95_duration_ms: 4000,
        prompt_tokens: 100,
        completion_tokens: 20,
        total_tokens: 120,
        estimated_cost_usd: "0.01",
        cost_complete: true,
        last_run_at: "2030-01-10T11:00:00Z",
        last_run_status: "COMPLETED",
        sparkline: [0, 1, 1],
      },
      {
        workflow_id: "44444444-4444-4444-8444-444444444444",
        name: "Triage",
        archived: true,
        runs: 5,
        failures: 0,
        success_rate: 1,
        p50_duration_ms: 1000,
        p95_duration_ms: 1000,
        prompt_tokens: 0,
        completion_tokens: 0,
        total_tokens: 0,
        estimated_cost_usd: "0",
        cost_complete: true,
        last_run_at: "2030-01-09T11:00:00Z",
        last_run_status: "FAILED",
        sparkline: [2, 2, 1],
      },
    ],
  },
  models: {
    range: RANGE,
    models: [
      {
        model: "gpt-x",
        steps: 2,
        llm_calls: 3,
        prompt_tokens: 150,
        completion_tokens: 30,
        total_tokens: 180,
        estimated_cost_usd: "0.009",
        cost_complete: true,
        cost_share: 0.75,
        avg_latency_ms: 2000,
      },
      {
        model: "mini",
        steps: 1,
        llm_calls: 1,
        prompt_tokens: 5,
        completion_tokens: 5,
        total_tokens: 10,
        estimated_cost_usd: "0.003",
        cost_complete: false,
        cost_share: 0.25,
        avg_latency_ms: 500,
      },
    ],
    agents: [],
  },
  steps: {
    range: RANGE,
    nodes: [],
    node_types: [],
    slowest: [
      {
        workflow_id: WF,
        workflow_name: "Digest",
        node_id: "classify",
        node_type: "agent",
        runs: 4,
        failures: 1,
        failure_rate: 0.25,
        retries: 1,
        p50_duration_ms: 1000,
        p95_duration_ms: 9000,
      },
    ],
    failing: [],
  },
  failures: {
    range: RANGE,
    groups: [
      {
        reason: "=Timeout after #s",
        count: 2,
        first_seen: "2030-01-08T10:00:00Z",
        last_seen: "2030-01-09T10:00:00Z",
        workflows: [{ workflow_id: WF, name: "Digest" }],
        example_execution_ids: ["aaaaaaaa-aaaa-4aaa-8aaa-000000000001"],
      },
    ],
    trend: days.map((start) => ({ start, failed: 1, finished: 2, failure_rate: 0.5 })),
  },
  approvals: {
    range: RANGE,
    totals: {
      total: 4,
      pending: 1,
      approved: 1,
      rejected: 1,
      expired: 1,
      median_decision_ms: 90000,
    },
    by_workflow: [],
    by_tool: [
      {
        tool_name: null,
        total: 2,
        pending: 1,
        approved: 0,
        rejected: 0,
        expired: 1,
        median_decision_ms: null,
      },
    ],
  },
};

type FakeApi = Omit<DashboardApi, "insight"> & {
  insight: ReturnType<
    typeof vi.fn<
      (org: string, view: View, range?: unknown, workflowId?: string) => Promise<unknown>
    >
  >;
};

function fakeApi(): FakeApi {
  return {
    insight: vi.fn((_org: string, view: View) => Promise.resolve<unknown>(FIXTURES[view])),
    workflowNames: vi.fn().mockResolvedValue(new Map([[WF, "Digest"]])),
  };
}

const show = (api: FakeApi, initialQuery = "") =>
  render(
    <DashboardScreen
      organizationId={ORG}
      initialQuery={initialQuery}
      api={api as unknown as DashboardApi}
      now={() => NOW}
    />,
  );

beforeEach(() => {
  router.replace.mockReset();
});

afterEach(() => {
  vi.restoreAllMocks();
});

describe("DashboardScreen", () => {
  it("opens on the overview for the last 7 days with KPI changes and a partial cost", async () => {
    const api = fakeApi();
    show(api);

    expect(await screen.findByText("Runs")).toBeInTheDocument();
    expect(api.insight).toHaveBeenCalledWith(
      ORG,
      "overview",
      { from: new Date(NOW.getTime() - 7 * 86_400_000).toISOString(), to: NOW.toISOString() },
      "",
    );
    const runs = screen.getByText("Runs").parentElement as HTMLElement;
    expect(within(runs).getByText("8")).toBeInTheDocument();
    expect(within(runs).getByText("▲ 300%")).toBeInTheDocument();
    const costTile = screen.getByText("Estimated cost").parentElement as HTMLElement;
    expect(within(costTile).getByText("$0.012")).toBeInTheDocument();
    expect(within(costTile).getByText("partial")).toBeInTheDocument();
    expect(screen.getByText("Approvals waiting").parentElement).toHaveTextContent("3");
    expect(screen.getByRole("list", { name: "Runs over time" })).toBeInTheDocument();
    expect(screen.getByRole("figure", { name: "Cost over time" })).toBeInTheDocument();
    expect(screen.getByRole("list", { name: "Runs by trigger" })).toHaveTextContent("75%");
  });

  it("starts from the period, workflow and tab in the URL", async () => {
    const api = fakeApi();
    show(api, `period=30d&workflow=${WF}&tab=failures`);

    expect(await screen.findByRole("tab", { name: "Failures" })).toHaveAttribute(
      "aria-selected",
      "true",
    );
    expect(screen.getByRole("button", { name: "30 days" })).toHaveAttribute("aria-pressed", "true");
    await waitFor(() => {
      expect(api.insight).toHaveBeenCalledWith(ORG, "failures", expect.any(Object), WF);
    });
    const range = api.insight.mock.calls[0]?.[2] as { from: string; to: string };
    expect(new Date(range.to).getTime() - new Date(range.from).getTime()).toBe(30 * 86_400_000);
  });

  it("writes the period and tab to the URL and loads that view", async () => {
    const api = fakeApi();
    show(api);
    await screen.findByText("Runs");

    await userEvent.click(screen.getByRole("button", { name: "Today" }));
    expect(router.replace).toHaveBeenLastCalledWith("/dashboard?period=today", { scroll: false });

    await userEvent.click(screen.getByRole("tab", { name: "Agents & models" }));
    expect(router.replace).toHaveBeenLastCalledWith("/dashboard?period=today&tab=models", {
      scroll: false,
    });
    expect(await screen.findByRole("list", { name: "Share of cost by model" })).toHaveTextContent(
      "75%",
    );
    expect(api.insight).toHaveBeenLastCalledWith(
      ORG,
      "models",
      { from: new Date(2030, 0, 10).toISOString(), to: NOW.toISOString() },
      "",
    );
  });

  it("an incomplete custom range asks for dates instead of loading", async () => {
    const api = fakeApi();
    show(api, "period=custom&from=2030-01-05");

    expect(await screen.findByText("Choose the days to show")).toBeInTheDocument();
    expect(api.insight).not.toHaveBeenCalled();
  });

  it("the workflows table sorts, and opening a workflow drills into its charts and slowest steps", async () => {
    const api = fakeApi();
    show(api, "tab=workflows");

    const table = await screen.findByRole("table", { name: "Workflows" });
    const names = () =>
      within(table)
        .getAllByRole("row")
        .slice(1)
        .map((r) => within(r).getAllByRole("cell")[0]?.textContent);
    expect(names()).toEqual(["Triagedeleted", "Digest"]); // by runs, most first
    await userEvent.click(within(table).getByRole("button", { name: "Failures" }));
    expect(names()).toEqual(["Digest", "Triagedeleted"]);
    expect(within(table).getByRole("img", { name: "Runs per day: 0, 1, 1" })).toBeInTheDocument();

    await userEvent.click(within(table).getByRole("button", { name: "Digest" }));

    expect(router.replace).toHaveBeenLastCalledWith(`/dashboard?workflow=${WF}&tab=workflows`, {
      scroll: false,
    });
    expect(await screen.findByRole("heading", { name: "Digest" })).toBeInTheDocument();
    expect(screen.getByRole("table", { name: "Slowest steps" })).toHaveTextContent("classify");
    expect(api.insight).toHaveBeenCalledWith(ORG, "overview", expect.any(Object), WF);
    expect(api.insight).toHaveBeenCalledWith(ORG, "steps", expect.any(Object), WF);

    await userEvent.click(screen.getByRole("button", { name: "All workflows" }));
    expect(await screen.findByRole("table", { name: "Workflows" })).toBeInTheDocument();
  });

  it("downloads a table as CSV made in the browser", async () => {
    const created: Blob[] = [];
    vi.spyOn(URL, "createObjectURL").mockImplementation((blob) => {
      created.push(blob as Blob);
      return "blob:x";
    });
    vi.spyOn(URL, "revokeObjectURL").mockImplementation(() => undefined);
    vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => undefined);
    show(fakeApi(), "tab=failures");

    await userEvent.click(
      await screen.findByRole("button", { name: "Download Failures by reason as CSV" }),
    );

    expect(created).toHaveLength(1);
    const text = await created[0]?.text();
    expect(text?.split("\r\n")[0]).toBe("Reason,Count,First seen,Last seen,Workflows,Example runs");
    expect(text).toContain("'=Timeout after #s,2"); // a formula-looking reason is neutralised
  });

  it("failures link to example runs and approvals show counts and decision time", async () => {
    show(fakeApi(), "tab=failures");
    expect(await screen.findByRole("link", { name: "Open run aaaaaaaa" })).toHaveAttribute(
      "href",
      `/executions/${ORG}/aaaaaaaa-aaaa-4aaa-8aaa-000000000001`,
    );

    await userEvent.click(screen.getByRole("tab", { name: "Approvals" }));
    const median = (await screen.findByText("Median time to decision")).parentElement;
    expect(median).toHaveTextContent("1m 30s");
    expect(screen.getByRole("table", { name: "Approvals per tool" })).toHaveTextContent(
      "Approval step",
    );
    expect(screen.getByRole("region", { name: "Approvals per workflow" })).toHaveTextContent(
      "No data for this period",
    );
  });

  it("an empty period says so in every chart", async () => {
    const api = fakeApi();
    api.insight.mockResolvedValue({
      ...FIXTURES.overview,
      kpis: { ...FIXTURES.overview.kpis, runs: { value: 0, previous: 0 } },
      series: days.map((start) => ({
        start,
        completed: 0,
        failed: 0,
        other: 0,
        total_tokens: 0,
        estimated_cost_usd: "0",
      })),
      triggers: [],
    });
    show(api);

    expect(await screen.findAllByText("No data for this period")).toHaveLength(4);
  });

  it("shows placeholders while loading and Try again when the API fails", async () => {
    const api = fakeApi();
    api.insight.mockReturnValueOnce(new Promise(() => undefined));
    const { container } = show(api);
    expect(container.querySelector("[aria-busy='true']")).not.toBeNull();

    api.insight.mockRejectedValueOnce(new ApiError(502, "down"));
    await userEvent.click(screen.getByRole("button", { name: "Refresh" }));
    expect(await screen.findByText("The dashboard could not be loaded")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(await screen.findByText("Runs")).toBeInTheDocument();
  });

  it("sends a signed-out visitor to the login page", async () => {
    const api = fakeApi();
    api.insight.mockRejectedValue(new ApiError(401, "x"));
    show(api);
    await waitFor(() => {
      expect(router.replace).toHaveBeenCalledWith("/login");
    });
  });
});
