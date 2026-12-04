import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { stubReactFlowDom } from "@/features/executions/components/reactFlowTestDom";
import {
  ORG_ID,
  at,
  detail,
  linearGraph,
  rawExecution,
  rawStep,
} from "@/features/executions/model/fixtures";
import { parseExecutionInfo, parseStepDetail } from "@/features/executions/model/schemas";

const api = vi.hoisted(() => ({
  listExecutions: vi.fn(),
  getExecutionDetail: vi.fn(),
  getRunDefinition: vi.fn(),
  getStepDetail: vi.fn(),
  getStepPayload: vi.fn(),
}));
vi.mock("@/features/executions/api", () => api);

import { WorkflowRuns } from "./WorkflowRuns";

stubReactFlowDom();

const WF = "33333333-3333-4333-8333-333333333333";
const RUN_A = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa";
const RUN_B = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb";
const RUN_C = "cccccccc-cccc-4ccc-8ccc-cccccccccccc";

const info = (over: Record<string, unknown>) => {
  const parsed = parseExecutionInfo(rawExecution(over));
  if (!parsed) throw new Error("bad fixture");
  return parsed;
};

const newer = info({
  id: RUN_A,
  status: "FAILED",
  created_at: at(100),
  started_at: at(100),
  duration_ms: 2500,
  trigger_type: "manual",
});
const older = info({
  id: RUN_B,
  status: "COMPLETED",
  created_at: at(0),
  started_at: at(0),
  duration_ms: 1000,
  trigger_type: "schedule",
});

const runDetail = (id: string, status: string, steps: Record<string, unknown>[]) =>
  detail(steps, { id, status });

beforeEach(() => {
  for (const fn of Object.values(api)) fn.mockReset();
  api.getRunDefinition.mockResolvedValue(linearGraph(["start", "boom"]));
  api.getStepDetail.mockImplementation((_o: string, _e: string, stepId: string) =>
    Promise.resolve(
      parseStepDetail(
        rawStep({ id: stepId, node_id: "boom", status: "FAILED", output: { text: "the output" } }),
      ),
    ),
  );
  api.getExecutionDetail.mockImplementation((_o: string, id: string) =>
    Promise.resolve(
      runDetail(id, id === RUN_A ? "FAILED" : "COMPLETED", [
        rawStep({ node_id: "start" }),
        rawStep({ node_id: "boom", status: id === RUN_A ? "FAILED" : "COMPLETED" }),
      ]),
    ),
  );
});

const renderRuns = (props: Partial<Parameters<typeof WorkflowRuns>[0]> = {}) =>
  render(<WorkflowRuns organizationId={ORG_ID} workflowId={WF} {...props} />);

describe("WorkflowRuns: the list", () => {
  it("lists this workflow's runs newest first with status, trigger and duration", async () => {
    api.listExecutions.mockResolvedValue({ items: [older, newer], next_cursor: null });
    renderRuns();

    const list = await screen.findByRole("listbox", { name: "Runs" });
    const options = within(list).getAllByRole("option");
    expect(options).toHaveLength(2);
    expect(options[0]).toHaveTextContent("Failed");
    expect(options[0]).toHaveTextContent("manual");
    expect(options[0]).toHaveTextContent("2.5 s");
    expect(options[1]).toHaveTextContent("Completed");
    expect(options[1]).toHaveTextContent("schedule");
    expect(api.listExecutions).toHaveBeenCalledWith(ORG_ID, { workflowId: WF, cursor: null });
    // The newest run is opened straight away.
    expect(options[0]).toHaveAttribute("aria-selected", "true");
    expect(options[1]).toHaveAttribute("aria-selected", "false");
  });

  it("says how to make a first run when there are none", async () => {
    api.listExecutions.mockResolvedValue({ items: [], next_cursor: null });
    renderRuns();
    expect(await screen.findByText("No runs yet — click Test run")).toBeInTheDocument();
  });

  it("loads older runs with the cursor", async () => {
    const user = userEvent.setup();
    api.listExecutions
      .mockResolvedValueOnce({ items: [newer], next_cursor: "page-2" })
      .mockResolvedValueOnce({ items: [older], next_cursor: null });
    renderRuns();

    await user.click(await screen.findByRole("button", { name: "Load more" }));
    await waitFor(() => {
      expect(screen.getAllByRole("option")).toHaveLength(2);
    });
    expect(api.listExecutions).toHaveBeenLastCalledWith(ORG_ID, {
      workflowId: WF,
      cursor: "page-2",
    });
    expect(screen.queryByRole("button", { name: "Load more" })).not.toBeInTheDocument();
  });

  it("refreshes the list on demand, keeping older pages", async () => {
    const user = userEvent.setup();
    const newest = info({ id: RUN_C, status: "RUNNING", created_at: at(200) });
    api.listExecutions
      .mockResolvedValueOnce({ items: [newer, older], next_cursor: null })
      .mockResolvedValueOnce({ items: [newest, newer], next_cursor: "x" });
    renderRuns();
    await screen.findAllByRole("option");

    await user.click(screen.getByRole("button", { name: "Refresh runs" }));
    await waitFor(() => {
      expect(screen.getAllByRole("option")).toHaveLength(3);
    });
    expect(screen.getAllByRole("option")[0]).toHaveTextContent("Running");
  });

  it("shows an error with a retry when the list cannot be loaded", async () => {
    const user = userEvent.setup();
    api.listExecutions
      .mockRejectedValueOnce(new Error("down"))
      .mockResolvedValue({ items: [newer], next_cursor: null });
    renderRuns();
    expect(await screen.findByText("The runs could not be loaded")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Try again" }));
    expect(await screen.findByRole("option")).toBeInTheDocument();
  });
});

describe("WorkflowRuns: the selected run", () => {
  it("draws the run's graph, opens the failed node's step and links to the full run", async () => {
    api.listExecutions.mockResolvedValue({ items: [newer, older], next_cursor: null });
    renderRuns();

    const graph = await screen.findByRole("region", { name: "Run graph" });
    expect(api.getRunDefinition).toHaveBeenCalledWith(ORG_ID, WF, newer.workflow_version_id);
    const boom = await within(graph).findByRole("button", { name: "Node boom: Failed" });
    expect(boom).toHaveAttribute("aria-pressed", "true");
    const card = await screen.findByRole("listitem", { name: "Step boom" });
    expect(await within(card).findAllByText(/the output/)).not.toHaveLength(0);
    expect(screen.getByRole("link", { name: "Open full run" })).toHaveAttribute(
      "href",
      `/executions/${ORG_ID}/${RUN_A}`,
    );
  });

  it("opens the node that failed in the end, not one whose retry succeeded", async () => {
    api.listExecutions.mockResolvedValue({ items: [newer], next_cursor: null });
    api.getRunDefinition.mockResolvedValue(linearGraph(["start", "retried", "boom"]));
    api.getExecutionDetail.mockResolvedValue(
      runDetail(RUN_A, "FAILED", [
        rawStep({ node_id: "start" }),
        rawStep({ node_id: "retried", attempt: 1, status: "FAILED" }),
        rawStep({ node_id: "retried", attempt: 2, status: "COMPLETED" }),
        rawStep({ node_id: "boom", status: "FAILED" }),
      ]),
    );
    renderRuns();

    const graph = await screen.findByRole("region", { name: "Run graph" });
    expect(await within(graph).findByRole("button", { name: "Node boom: Failed" })).toHaveAttribute(
      "aria-pressed",
      "true",
    );
  });

  it("clicking a node shows that node's step; a node that did not run says so", async () => {
    const user = userEvent.setup();
    api.getRunDefinition.mockResolvedValue(linearGraph(["start", "boom", "later"]));
    api.listExecutions.mockResolvedValue({ items: [newer], next_cursor: null });
    renderRuns();

    await user.click(await screen.findByRole("button", { name: "Node start: Completed" }));
    expect(await screen.findByRole("listitem", { name: "Step start" })).toBeInTheDocument();
    expect(screen.queryByRole("listitem", { name: "Step boom" })).not.toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "Node later: Not reached" }));
    expect(screen.getByText("This node did not run in this execution.")).toBeInTheDocument();
  });

  it("switches runs from the list with the mouse and the keyboard", async () => {
    const user = userEvent.setup();
    api.listExecutions.mockResolvedValue({ items: [newer, older], next_cursor: null });
    renderRuns();
    const [first, second] = await screen.findAllByRole("option");
    if (!first || !second) throw new Error("expected two runs");

    await user.click(second);
    expect(second).toHaveAttribute("aria-selected", "true");
    await waitFor(() => {
      expect(screen.getByRole("link", { name: "Open full run" })).toHaveAttribute(
        "href",
        `/executions/${ORG_ID}/${RUN_B}`,
      );
    });
    expect(await screen.findByRole("button", { name: "Node boom: Completed" })).toBeVisible();

    second.focus();
    await user.keyboard("{ArrowUp}");
    expect(first).toHaveFocus();
    await user.keyboard("{Enter}");
    expect(first).toHaveAttribute("aria-selected", "true");
  });

  it("keeps a running run up to date", async () => {
    const running = info({ id: RUN_A, status: "RUNNING", created_at: at(100) });
    api.listExecutions
      .mockResolvedValueOnce({ items: [running], next_cursor: null })
      .mockResolvedValue({
        items: [{ ...running, status: "COMPLETED", rawStatus: "COMPLETED" }],
        next_cursor: null,
      });
    api.getExecutionDetail
      .mockResolvedValueOnce(
        runDetail(RUN_A, "RUNNING", [rawStep({ node_id: "start", status: "RUNNING" })]),
      )
      .mockResolvedValue(
        runDetail(RUN_A, "COMPLETED", [
          rawStep({ node_id: "start" }),
          rawStep({ node_id: "boom" }),
        ]),
      );
    renderRuns({ pollIntervalMs: 20 });

    expect(await screen.findByRole("button", { name: "Node start: Running" })).toBeVisible();
    expect(await screen.findByRole("button", { name: "Node boom: Completed" })).toBeVisible();
    await waitFor(() => {
      expect(within(screen.getByRole("option")).getByText("Completed")).toBeVisible();
    });
    const calls = api.getExecutionDetail.mock.calls.length;
    await new Promise((r) => setTimeout(r, 80));
    // Finished: polling stops.
    expect(api.getExecutionDetail.mock.calls.length).toBe(calls);
  });
});
