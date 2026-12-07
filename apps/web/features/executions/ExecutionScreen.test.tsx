import { act, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { ApiError } from "@/lib/apiClient";

import { stubReactFlowDom } from "./components/reactFlowTestDom";
import {
  EXECUTION_ID,
  ORG_ID,
  at,
  detail,
  linearGraph,
  rawStep,
  stepEvent,
} from "./model/fixtures";
import { parseStepDetail } from "./model/schemas";

stubReactFlowDom();

const api = vi.hoisted(() => ({
  getExecutionDetail: vi.fn(),
  getStepDetail: vi.fn(),
  getStepPayload: vi.fn(),
  listLogs: vi.fn(),
  listWorkflowNames: vi.fn(),
  openStream: vi.fn(),
  getRunDefinition: vi.fn(),
  rerunExecution: vi.fn(),
  isWorkflowArchived: vi.fn(),
}));
vi.mock("./api", async () => ({
  ...api,
  ApiError: (await import("@/lib/apiClient")).ApiError,
  UnexpectedResponse: class extends Error {},
}));
const router = vi.hoisted(() => ({ replace: vi.fn(), push: vi.fn() }));
vi.mock("next/navigation", () => ({ useRouter: () => router }));

import { ExecutionScreen } from "./ExecutionScreen";

const enc = new TextEncoder();
const frame = (e: ReturnType<typeof stepEvent>) =>
  `id: ${String(e.seq)}\nevent: ${e.kind}\ndata: ${JSON.stringify(e)}\n\n`;

beforeEach(() => {
  for (const fn of Object.values(api)) fn.mockReset();
  router.replace.mockReset();
  api.listWorkflowNames.mockResolvedValue(
    new Map([["33333333-3333-4333-8333-333333333333", "Nightly sync"]]),
  );
  api.listLogs.mockResolvedValue({ items: [], next_cursor: null });
  api.getStepDetail.mockReturnValue(new Promise(() => undefined));
  api.getRunDefinition.mockReturnValue(new Promise(() => undefined));
  api.isWorkflowArchived.mockResolvedValue(false);
});

const renderScreen = (executionId = EXECUTION_ID, organizationId = ORG_ID) =>
  render(<ExecutionScreen organizationId={organizationId} executionId={executionId} />);

describe("ExecutionScreen: access and failures", () => {
  it("shows the same not-found page for a malformed id, a missing Execution and another organization's one", async () => {
    renderScreen("not-a-uuid");
    expect(await screen.findByRole("heading", { name: "Execution not found" })).toBeInTheDocument();
    expect(api.getExecutionDetail).not.toHaveBeenCalled();
    const bad = document.body.textContent;
    document.body.innerHTML = "";

    api.getExecutionDetail.mockRejectedValue(new ApiError(404, "nope"));
    renderScreen();
    expect(await screen.findByRole("heading", { name: "Execution not found" })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: /back to executions/i })).toHaveAttribute(
      "href",
      `/executions/${ORG_ID}`,
    );
    expect(document.body.textContent).toBe(bad);
  });

  it("sends a signed-out visitor to the login screen", async () => {
    api.getExecutionDetail.mockRejectedValue(new ApiError(401, "x"));
    renderScreen();
    await waitFor(() => {
      expect(router.replace).toHaveBeenCalledWith("/login");
    });
  });

  it("an unreachable API gives an inline error with Try again, and the screen recovers", async () => {
    api.getExecutionDetail
      .mockRejectedValueOnce(new ApiError(502, "x"))
      .mockResolvedValue(detail([], { status: "COMPLETED" }));
    renderScreen();

    expect(await screen.findByText("The Execution could not be loaded")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Try again" }));

    expect(await screen.findByRole("heading", { name: "Execution" })).toBeInTheDocument();
  });
});

describe("ExecutionScreen: past Executions", () => {
  const finished = detail(
    [
      rawStep({ node_id: "start", started_at: at(0), finished_at: at(1) }),
      rawStep({
        node_id: "boom",
        status: "FAILED",
        started_at: at(1),
        finished_at: at(3),
        failure_reason: "it broke",
        error: { message: "it broke" },
      }),
      rawStep({ node_id: "odd", status: "TELEPORTING", started_at: at(3), finished_at: at(4) }),
    ],
    {
      status: "FAILED",
      failure_reason: "it broke",
      finished_at: at(4),
      duration_ms: 4000,
      usage: {
        llm_calls: 1,
        prompt_tokens: 5,
        completion_tokens: 2,
        total_tokens: 7,
        estimated_cost_usd: "0.001",
        cost_complete: false,
      },
    },
  );

  it("offers Run again in the header, which starts the same run and opens it", async () => {
    const user = userEvent.setup();
    api.getExecutionDetail.mockResolvedValue(finished);
    api.rerunExecution.mockResolvedValue({ id: "99999999-9999-4999-8999-999999999999" });
    renderScreen();

    const header = await screen.findByRole("region", { name: "Execution summary" });
    await user.click(within(header).getByRole("button", { name: "Run again" }));

    expect(api.rerunExecution).toHaveBeenCalledWith(ORG_ID, EXECUTION_ID);
    await waitFor(() => {
      expect(router.push).toHaveBeenCalledWith(
        `/executions/${ORG_ID}/99999999-9999-4999-8999-999999999999`,
      );
    });
  });

  it("a terminal Execution never opens a stream and renders its header and Timeline", async () => {
    api.getExecutionDetail.mockResolvedValue(finished);
    renderScreen();

    expect(await screen.findByRole("row", { name: /boom/ })).toBeInTheDocument();
    const header = screen.getByRole("region", { name: "Execution summary" });
    expect(within(header).getByText("Failed")).toBeInTheDocument();
    expect(within(header).getByText("it broke")).toBeInTheDocument();
    expect(within(header).getByText("Nightly sync")).toBeInTheDocument();
    expect(within(header).getByText(/7 tokens/)).toBeInTheDocument();
    expect(within(header).getByText(/\$0\.001 \(partial\)/)).toBeInTheDocument();
    expect(within(header).queryByText("playground")).toBeNull();
    expect(
      within(screen.getByRole("row", { name: /odd/ })).getByText("Unknown"),
    ).toBeInTheDocument();
    expect(api.openStream).not.toHaveBeenCalled();
  });

  it("the Run report shows each Step's output and Tool calls without opening the inspector", async () => {
    api.getExecutionDetail.mockResolvedValue(finished);
    api.getStepDetail.mockImplementation((_o: string, _e: string, id: string) => {
      const step = finished.steps.find((s) => s.id === id);
      return Promise.resolve(
        parseStepDetail({
          ...step,
          status: step?.rawStatus,
          input: { q: 1 },
          output: { text: "five headlines here" },
          tool_calls: [{ name: "web.search", arguments: { query: "x" }, result: { n: 1 } }],
        }),
      );
    });
    renderScreen();

    const report = await screen.findByRole("region", { name: "Run report" });
    expect((await within(report).findAllByText(/five headlines here/)).length).toBeGreaterThan(0);
    expect((await within(report).findAllByText("web.search")).length).toBeGreaterThan(0);
  });

  it("shows the playground badge from the record, and only then", async () => {
    api.getExecutionDetail.mockResolvedValue(
      detail([], { status: "COMPLETED", playground: true, trigger_type: "manual" }),
    );
    renderScreen();

    expect(await screen.findByText("playground")).toBeInTheDocument();
  });

  it("says Waiting to start for a pending Execution with no Steps, and opens the stream", async () => {
    api.getExecutionDetail.mockResolvedValue(detail([], { status: "PENDING" }));
    api.openStream.mockResolvedValue(
      new Response(new ReadableStream({ start() {} }), { status: 200 }),
    );
    renderScreen();

    expect(await screen.findByText("Waiting to start")).toBeInTheDocument();
    await waitFor(() => {
      expect(api.openStream).toHaveBeenCalledWith(ORG_ID, EXECUTION_ID, 0, expect.any(AbortSignal));
    });
  });

  it("opens a Step in the inspector with Enter and Escape returns focus to its row", async () => {
    api.getExecutionDetail.mockResolvedValue(finished);
    api.getStepDetail.mockImplementation((_o: string, _e: string, id: string) => {
      const step = finished.steps.find((s) => s.id === id);
      return Promise.resolve(
        parseStepDetail({ ...step, status: step?.rawStatus, input: { q: 1 } }),
      );
    });
    renderScreen();

    const row = await screen.findByRole("row", { name: /boom/ });
    row.focus();
    await userEvent.keyboard("{Enter}");
    const inspector = await screen.findByRole("complementary", { name: "Step boom" });
    expect(row).toHaveAttribute("aria-selected", "true");

    await userEvent.click(within(inspector).getByRole("tab", { name: "Input and output" }));
    await userEvent.keyboard("{Escape}");

    await waitFor(() => {
      expect(screen.queryByRole("complementary")).toBeNull();
    });
    expect(screen.getByRole("row", { name: /boom/ })).toHaveFocus();
  });
});

describe("ExecutionScreen: run graph", () => {
  const run = detail(
    [
      rawStep({ node_id: "start", started_at: at(0), finished_at: at(1) }),
      rawStep({ node_id: "boom", status: "FAILED", failure_reason: "it broke" }),
    ],
    { status: "FAILED", finished_at: at(4) },
  );

  it("draws the run on the graph of the version it used, coloured by status", async () => {
    api.getExecutionDetail.mockResolvedValue(run);
    api.getRunDefinition.mockResolvedValue(linearGraph(["start", "boom", "after"]));
    renderScreen();

    const graph = await screen.findByRole("region", { name: "Run graph" });
    expect(api.getRunDefinition).toHaveBeenCalledWith(
      ORG_ID,
      "33333333-3333-4333-8333-333333333333",
      "44444444-4444-4444-8444-444444444444",
    );
    expect(await within(graph).findByRole("button", { name: "Node boom: Failed" })).toHaveAttribute(
      "data-status",
      "FAILED",
    );
    expect(within(graph).getByRole("button", { name: "Node after: Not reached" })).toBeVisible();
    // The graph comes before the report.
    const report = screen.getByRole("region", { name: "Run report" });
    expect(graph.compareDocumentPosition(report) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  });

  it("clicking a node highlights its Step card, and Show on graph highlights the node", async () => {
    const scroll = vi.fn();
    Element.prototype.scrollIntoView = scroll;
    api.getExecutionDetail.mockResolvedValue(run);
    api.getRunDefinition.mockResolvedValue(linearGraph(["start", "boom"]));
    renderScreen();

    const node = await screen.findByRole("button", { name: "Node boom: Failed" });
    await userEvent.click(node);
    const card = screen.getByRole("listitem", { name: "Step boom" });
    expect(card).toHaveAttribute("aria-current", "true");
    expect(scroll.mock.contexts).toContain(card);
    expect(screen.getByRole("button", { name: "Node boom: Failed" })).toHaveAttribute(
      "aria-pressed",
      "true",
    );

    await userEvent.click(
      within(screen.getByRole("listitem", { name: "Step start" })).getByRole("button", {
        name: "Show start on graph",
      }),
    );
    expect(screen.getByRole("button", { name: "Node start: Completed" })).toHaveAttribute(
      "aria-pressed",
      "true",
    );
    expect(screen.getByRole("listitem", { name: "Step start" })).toHaveAttribute(
      "aria-current",
      "true",
    );
    expect(scroll.mock.contexts).toContain(screen.getByRole("region", { name: "Run graph" }));
  });

  it("keeps the report when the graph cannot be loaded", async () => {
    api.getExecutionDetail.mockResolvedValue(run);
    api.getRunDefinition.mockRejectedValue(new ApiError(404, "gone"));
    renderScreen();

    expect(
      await screen.findByText("The workflow graph for this run could not be loaded"),
    ).toBeVisible();
    expect(screen.getByRole("region", { name: "Run report" })).toBeInTheDocument();
  });
});

describe("ExecutionScreen: live Executions", () => {
  const running = detail([rawStep({ node_id: "a", status: "RUNNING", finished_at: null })], {
    status: "RUNNING",
    finished_at: null,
    last_event_seq: 5,
  });

  it("follows the stream, announces changes politely and completion at once, without moving focus", async () => {
    api.getExecutionDetail.mockResolvedValue(running);
    let push!: (text: string) => void;
    api.openStream.mockResolvedValue(
      new Response(
        new ReadableStream({
          start(controller) {
            push = (t) => {
              controller.enqueue(enc.encode(t));
            };
          },
        }),
        { status: 200 },
      ),
    );
    renderScreen();
    const row = await screen.findByRole("row", { name: /a/ });
    row.focus();
    await waitFor(() => {
      expect(api.openStream).toHaveBeenCalled();
    });

    await act(async () => {
      push(frame(stepEvent(6, "a", "COMPLETED", 2)));
      await Promise.resolve();
    });

    await waitFor(() => {
      expect(
        within(screen.getByRole("row", { name: /a/ })).getByText("Completed"),
      ).toBeInTheDocument();
    });
    const live = screen.getByRole("status", { name: "Live updates" });
    expect(live).toHaveAttribute("aria-live", "polite");
    await waitFor(() => {
      expect(live).toHaveTextContent("1 Step completed");
    });
    expect(screen.getByRole("row", { name: /a/ })).toHaveFocus();

    await act(async () => {
      push(
        `id: 7\nevent: execution.status\ndata: ${JSON.stringify({ seq: 7, execution_id: EXECUTION_ID, node_id: null, attempt: null, kind: "execution.status", level: "info", message: "m", status: "COMPLETED", data: { status: "COMPLETED" }, created_at: at(3) })}\n\n`,
      );
      await Promise.resolve();
    });
    await waitFor(() => {
      expect(live).toHaveTextContent("Execution completed");
    });
  });

  it("shows the interrupted banner when the stream cannot open, keeping the Timeline", async () => {
    api.getExecutionDetail.mockResolvedValue(running);
    api.openStream.mockResolvedValue(new Response("", { status: 502 }));
    renderScreen();

    expect(await screen.findByText(/Live updates interrupted, reconnecting/)).toBeInTheDocument();
    expect(screen.getByRole("row", { name: /a/ })).toBeInTheDocument();
    expect(JSON.stringify(api.openStream.mock.calls)).not.toMatch(/token/i);
  });

  it("access lost: shows You no longer have access with a link to the list", async () => {
    api.getExecutionDetail.mockResolvedValue(running);
    api.openStream.mockResolvedValue(new Response("", { status: 403 }));
    renderScreen();

    expect(await screen.findByText("You no longer have access")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: /back to executions/i })).toBeInTheDocument();
  });
});
