import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { EXECUTION_ID, ORG_ID, logEvent, rawStep } from "../model/fixtures";
import { parseStepDetail, parseStepInfo, type StepDetail, type StepInfo } from "../model/schemas";

const api = vi.hoisted(() => ({
  getStepDetail: vi.fn(),
  getStepPayload: vi.fn(),
  listLogs: vi.fn(),
}));
vi.mock("../api", () => api);

import { Inspector } from "./Inspector";

const info = (over: Record<string, unknown>): StepInfo => {
  const parsed = parseStepInfo(rawStep(over));
  if (!parsed) throw new Error("bad");
  return parsed;
};
const detailOf = (step: StepInfo, extra: Record<string, unknown>): StepDetail => {
  const parsed = parseStepDetail({ ...step, status: step.rawStatus, ...extra });
  if (!parsed) throw new Error("bad");
  return parsed;
};

beforeEach(() => {
  api.getStepDetail.mockReset();
  api.getStepPayload.mockReset();
  api.listLogs.mockReset();
  api.listLogs.mockResolvedValue({ items: [], next_cursor: null });
});

function open(
  attempts: StepInfo[],
  extra: { logs?: ReturnType<typeof logEvent>[]; logsDropped?: boolean } = {},
) {
  return render(
    <Inspector
      organizationId={ORG_ID}
      executionId={EXECUTION_ID}
      nodeId={attempts[0]?.node_id ?? "n"}
      attempts={attempts}
      liveLogs={extra.logs ?? []}
      logsDropped={extra.logsDropped ?? false}
      onClose={() => undefined}
    />,
  );
}

describe("Inspector", () => {
  const a1 = info({
    node_id: "fetch",
    attempt: 1,
    status: "FAILED",
    error: { type: "ActivityFailed", message: "first failure" },
    failure_reason: "first failure",
  });
  const a2 = info({
    node_id: "fetch",
    attempt: 2,
    status: "FAILED",
    error: { type: "ActivityFailed", message: "second failure" },
    failure_reason: "second failure",
  });
  const a3 = info({
    node_id: "fetch",
    attempt: 3,
    status: "FAILED",
    error: { type: "ActivityFailed", message: "third failure" },
    failure_reason: "third failure",
  });

  it("the attempt selector switches every tab to that attempt's data", async () => {
    api.getStepDetail.mockImplementation((_o: string, _e: string, id: string) => {
      const step = [a1, a2, a3].find((s) => s.id === id) as StepInfo;
      return Promise.resolve(
        detailOf(step, { input: { q: `input of attempt ${String(step.attempt)}` }, output: null }),
      );
    });
    open([a1, a2, a3]);

    await userEvent.click(screen.getByRole("tab", { name: "Input and output" }));
    expect(await screen.findByText(/input of attempt 3/)).toBeInTheDocument();

    await userEvent.selectOptions(screen.getByLabelText("Attempt"), "1");

    expect(await screen.findByText(/input of attempt 1/)).toBeInTheDocument();
    expect(screen.queryByText(/input of attempt 3/)).toBeNull();
  });

  it("lists every attempt with its own error and highlights the final failure", async () => {
    api.getStepDetail.mockImplementation((_o: string, _e: string, id: string) =>
      Promise.resolve(detailOf([a1, a2, a3].find((s) => s.id === id) as StepInfo, {})),
    );
    open([a1, a2, a3]);

    await userEvent.click(screen.getByRole("tab", { name: "Attempts and errors" }));

    const panel = screen.getByRole("tabpanel");
    for (const text of ["first failure", "second failure", "third failure"]) {
      expect(within(panel).getByText(new RegExp(text))).toBeInTheDocument();
    }
    expect(within(panel).getByText("Final failure")).toBeInTheDocument();
  });

  it("shows each Agent attempt and Evaluator call of one Step with the unverified flag (ADR-027)", async () => {
    const step = info({ node_id: "write", attempt: 1, status: "COMPLETED" });
    api.getStepDetail.mockResolvedValue(
      detailOf(step, {
        evaluation: {
          outcome: "exhausted_returned_unverified",
          verified: false,
          attempts: [
            { attempt: 1, phase: "generation", prompt_tokens: 10, completion_tokens: 5 },
            {
              attempt: 1,
              phase: "evaluation",
              verdict: "fail",
              reasons: ["<b>rude</b>"],
              prompt_tokens: 7,
              completion_tokens: 3,
            },
          ],
        },
      }),
    );
    open([step]);

    await userEvent.click(screen.getByRole("tab", { name: "Attempts and errors" }));

    const list = await screen.findByRole("list", { name: "Evaluation attempts" });
    const rows = within(list).getAllByRole("listitem");
    expect(rows).toHaveLength(2);
    expect(rows[0]).toHaveTextContent("Attempt 1 · Agent run · 15 tokens");
    expect(rows[1]).toHaveTextContent("Attempt 1 · Evaluator · fail · 10 tokens");
    expect(rows[1]).toHaveTextContent("<b>rude</b>"); // plain text, never markup
    expect(screen.getByText("Unverified: the last output failed the rubric")).toBeInTheDocument();
  });

  it("a waiting Step shows the waiting state and offers no action", async () => {
    const waiting = info({ node_id: "ask", status: "WAITING_APPROVAL", finished_at: null });
    api.getStepDetail.mockResolvedValue(
      detailOf(waiting, {
        tool_calls: [{ name: "email.send", arguments: { to: "x" }, approval_state: "pending" }],
      }),
    );
    open([waiting]);

    expect((await screen.findAllByText("Waiting for approval")).length).toBeGreaterThan(0);
    await userEvent.click(screen.getByRole("tab", { name: "Tool calls" }));
    expect(await screen.findByText(/Approval pending/)).toBeInTheDocument();
    expect(
      screen.queryByRole("button", { name: /approve|reject|deny|cancel|run|execute/i }),
    ).toBeNull();
  });

  it("shows a would-have-called Tool call with its arguments and no result", async () => {
    const step = info({ node_id: "agent", tool_call_count: 1, would_have_called: true });
    api.getStepDetail.mockResolvedValue(
      detailOf(step, {
        model: "gpt-test",
        tool_calls: [
          { name: "web.search", arguments: { q: "cats" }, result: null, would_have_called: true },
        ],
      }),
    );
    open([step]);

    await userEvent.click(screen.getByRole("tab", { name: "Tool calls" }));

    const item = await screen.findByText(/Would have called/);
    expect(item.closest("li")?.textContent).toContain("web.search");
    expect(item.closest("li")?.textContent).toContain('"q": "cats"');
    expect(item.closest("li")?.textContent).toMatch(/not executed/i);
    expect(within(item.closest("li") as HTMLElement).queryByText("Result")).toBeNull();
  });

  it("says when a Step made no Tool calls", async () => {
    const step = info({ node_id: "plain" });
    api.getStepDetail.mockResolvedValue(detailOf(step, {}));
    open([step]);

    await userEvent.click(screen.getByRole("tab", { name: "Tool calls" }));

    expect(await screen.findByText("This Step made no Tool calls")).toBeInTheDocument();
  });

  it("the Usage tab shows model, tokens and cost, marking partial cost", async () => {
    const step = info({
      node_id: "ask",
      model: "gpt-test",
      usage: {
        llm_calls: 2,
        prompt_tokens: 30,
        completion_tokens: 10,
        total_tokens: 40,
        estimated_cost_usd: "0.0035",
        cost_complete: false,
      },
    });
    api.getStepDetail.mockResolvedValue(detailOf(step, {}));
    open([step]);

    await userEvent.click(screen.getByRole("tab", { name: "Usage" }));

    const panel = screen.getByRole("tabpanel");
    expect(within(panel).getByText("gpt-test")).toBeInTheDocument();
    expect(within(panel).getByText("40")).toBeInTheDocument();
    expect(within(panel).getByText(/\$0\.0035 \(partial\)/)).toBeInTheDocument();
  });

  it("the Logs tab loads this Step's logs from history and merges the live ones, noting dropped lines", async () => {
    const step = info({ node_id: "fetch" });
    api.getStepDetail.mockResolvedValue(detailOf(step, {}));
    api.listLogs.mockResolvedValue({
      items: [logEvent(4, "from history", "fetch")],
      next_cursor: null,
    });
    open([step], {
      logs: [logEvent(9, "from the stream", "fetch"), logEvent(4, "from history", "fetch")],
      logsDropped: true,
    });

    await userEvent.click(screen.getByRole("tab", { name: "Logs" }));

    expect(await screen.findByText("from history")).toBeInTheDocument();
    expect(screen.getByText("from the stream")).toBeInTheDocument();
    expect(screen.getAllByText("from history")).toHaveLength(1); // de-duplicated by seq
    expect(screen.getByText(/Older log lines are not kept here/)).toBeInTheDocument();
    expect(api.listLogs).toHaveBeenCalledWith(ORG_ID, EXECUTION_ID, {
      nodeId: "fetch",
      cursor: null,
    });
  });

  it("an error loading the detail is shown inline with Try again", async () => {
    api.getStepDetail
      .mockRejectedValueOnce(new Error("down"))
      .mockResolvedValue(detailOf(a1, { input: { q: 1 } }));
    open([a1]);

    expect(await screen.findByText("The Step details could not be loaded")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Try again" }));

    await waitFor(() => {
      expect(screen.queryByText("The Step details could not be loaded")).toBeNull();
    });
  });

  it("inspector tabs follow the tabs pattern: arrow keys move between them", async () => {
    api.getStepDetail.mockResolvedValue(detailOf(a1, {}));
    open([a1]);

    const tabs = screen.getAllByRole("tab");
    tabs[0]?.focus();
    await userEvent.keyboard("{ArrowRight}");

    expect(tabs[1]).toHaveFocus();
    expect(tabs[1]).toHaveAttribute("aria-selected", "true");
    expect(tabs.filter((t) => t.tabIndex === 0)).toHaveLength(1);
  });
});
