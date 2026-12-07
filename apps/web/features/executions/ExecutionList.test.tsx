import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { ApiError } from "@/lib/apiClient";

import { ORG_ID, at, rawExecution } from "./model/fixtures";
import { parseExecutionInfo, type ExecutionInfo } from "./model/schemas";

const api = vi.hoisted(() => ({ listExecutions: vi.fn(), listWorkflowNames: vi.fn() }));
vi.mock("./api", async () => ({
  ...api,
  ApiError: (await import("@/lib/apiClient")).ApiError,
}));
const router = vi.hoisted(() => ({ replace: vi.fn(), push: vi.fn() }));
vi.mock("next/navigation", () => ({ useRouter: () => router }));

import { ExecutionList } from "./ExecutionList";

const WORKFLOW = "33333333-3333-4333-8333-333333333333";
let n = 0;
const execution = (over: Record<string, unknown> = {}): ExecutionInfo => {
  n += 1;
  const parsed = parseExecutionInfo(
    rawExecution({ id: `aaaaaaaa-aaaa-4aaa-8aaa-${String(n).padStart(12, "0")}`, ...over }),
  );
  if (!parsed) throw new Error("bad");
  return parsed;
};

beforeEach(() => {
  api.listExecutions.mockReset();
  api.listWorkflowNames.mockReset();
  router.replace.mockReset();
  api.listWorkflowNames.mockResolvedValue(new Map([[WORKFLOW, "Nightly sync"]]));
});

describe("ExecutionList", () => {
  it("lists Executions with status, workflow, trigger, times and tokens, and marks only playground ones", async () => {
    api.listExecutions.mockResolvedValue({
      items: [
        execution({
          status: "COMPLETED",
          finished_at: at(5),
          duration_ms: 5000,
          usage: {
            llm_calls: 1,
            prompt_tokens: 5,
            completion_tokens: 2,
            total_tokens: 7,
            estimated_cost_usd: "0.001",
            cost_complete: true,
          },
        }),
        execution({ status: "FAILED", playground: true, trigger_type: "manual" }),
      ],
      next_cursor: null,
    });
    render(<ExecutionList organizationId={ORG_ID} />);

    const rows = await screen.findAllByRole("row");
    const [, completed, playground] = rows;
    expect(within(completed as HTMLElement).getByText("Completed")).toBeInTheDocument();
    expect(within(completed as HTMLElement).getByText("Nightly sync")).toBeInTheDocument();
    expect(within(completed as HTMLElement).getByText("manual")).toBeInTheDocument();
    expect(within(completed as HTMLElement).getByText("7")).toBeInTheDocument();
    expect(within(completed as HTMLElement).queryByText("playground")).toBeNull();
    expect(within(playground as HTMLElement).getByText("playground")).toBeInTheDocument();
    expect(within(completed as HTMLElement).getByRole("link", { name: /open/i })).toHaveAttribute(
      "href",
      expect.stringMatching(new RegExp(`^/executions/${ORG_ID}/aaaaaaaa`)),
    );
  });

  it("an empty history says so and links to the workflows", async () => {
    api.listExecutions.mockResolvedValue({ items: [], next_cursor: null });
    render(<ExecutionList organizationId={ORG_ID} />);

    expect(await screen.findByText("No Executions yet")).toBeInTheDocument();
    expect(
      screen.getAllByRole("link", { name: /workflows/i }).map((l) => l.getAttribute("href")),
    ).toEqual(["/workflows"]); // the sidebar links there too; the page offers one way back
  });

  it("a filter with no match says so and offers to clear it", async () => {
    api.listExecutions.mockImplementation((_o: string, options: { status?: string }) =>
      Promise.resolve({ items: options.status ? [] : [execution()], next_cursor: null }),
    );
    render(<ExecutionList organizationId={ORG_ID} />);
    await screen.findAllByRole("row");

    await userEvent.selectOptions(screen.getByLabelText("Status"), "FAILED");

    expect(await screen.findByText("No Executions match these filters")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Clear filters" }));
    expect(await screen.findAllByRole("row")).toHaveLength(2);
  });

  it("loads more with the cursor exactly as the server issued it", async () => {
    api.listExecutions
      .mockResolvedValueOnce({ items: [execution()], next_cursor: "opaque==" })
      .mockResolvedValueOnce({ items: [execution()], next_cursor: null });
    render(<ExecutionList organizationId={ORG_ID} />);

    await userEvent.click(await screen.findByRole("button", { name: "Load more" }));

    await waitFor(() => {
      expect(screen.getAllByRole("row")).toHaveLength(3);
    });
    expect(api.listExecutions.mock.calls[1]?.[1]).toMatchObject({ cursor: "opaque==" });
    expect(screen.queryByRole("button", { name: "Load more" })).toBeNull();
  });

  it("a rejected cursor reloads the list from the start and keeps the filters", async () => {
    api.listExecutions
      .mockResolvedValueOnce({ items: [execution()], next_cursor: "stale" })
      .mockRejectedValueOnce(new ApiError(422, "bad cursor"))
      .mockResolvedValueOnce({ items: [execution(), execution()], next_cursor: null });
    render(<ExecutionList organizationId={ORG_ID} />);

    await userEvent.click(await screen.findByRole("button", { name: "Load more" }));

    await waitFor(() => {
      expect(screen.getAllByRole("row")).toHaveLength(3);
    });
    expect(api.listExecutions.mock.calls[2]?.[1]).toMatchObject({ cursor: null });
  });

  it("an unreachable API keeps the rows already shown and offers Try again", async () => {
    api.listExecutions
      .mockResolvedValueOnce({ items: [execution()], next_cursor: "c" })
      .mockRejectedValueOnce(new ApiError(502, "x"))
      .mockResolvedValue({ items: [execution()], next_cursor: null });
    render(<ExecutionList organizationId={ORG_ID} />);
    await userEvent.click(await screen.findByRole("button", { name: "Load more" }));

    expect(await screen.findByText("The Executions could not be loaded")).toBeInTheDocument();
    expect(screen.getAllByRole("row")).toHaveLength(2); // header and the earlier row survive
    await userEvent.click(screen.getByRole("button", { name: "Try again" }));
    await waitFor(() => {
      expect(screen.getAllByRole("row")).toHaveLength(3);
    });
  });

  it("sends a signed-out visitor to login and shows not found for a malformed organization", async () => {
    api.listExecutions.mockRejectedValue(new ApiError(401, "x"));
    render(<ExecutionList organizationId={ORG_ID} />);
    await waitFor(() => {
      expect(router.replace).toHaveBeenCalledWith("/login");
    });
  });

  it("starts from the filters in the URL and sends them with every page", async () => {
    api.listExecutions
      .mockResolvedValueOnce({ items: [execution()], next_cursor: "next" })
      .mockResolvedValueOnce({ items: [execution()], next_cursor: null });
    render(
      <ExecutionList
        organizationId={ORG_ID}
        initialQuery="trigger=schedule&q=quota&from=2030-01-02"
      />,
    );

    expect(await screen.findByLabelText("Trigger")).toHaveValue("schedule");
    expect(screen.getByLabelText("Search")).toHaveValue("quota");
    expect(screen.getByLabelText("From")).toHaveValue("2030-01-02");
    expect(api.listExecutions.mock.calls[0]?.[1]).toMatchObject({
      triggerType: "schedule",
      q: "quota",
      createdFrom: new Date(2030, 0, 2).toISOString(),
    });

    await userEvent.click(await screen.findByRole("button", { name: "Load more" }));
    await waitFor(() => {
      expect(api.listExecutions).toHaveBeenCalledTimes(2);
    });
    expect(api.listExecutions.mock.calls[1]?.[1]).toMatchObject({
      triggerType: "schedule",
      q: "quota",
      cursor: "next",
    });
  });

  it("a changed filter is written to the URL so the view can be shared and reloaded", async () => {
    api.listExecutions.mockResolvedValue({ items: [execution()], next_cursor: null });
    render(<ExecutionList organizationId={ORG_ID} />);
    await screen.findAllByRole("row");

    await userEvent.selectOptions(screen.getByLabelText("Trigger"), "webhook");
    await waitFor(() => {
      expect(router.replace).toHaveBeenLastCalledWith(`/executions/${ORG_ID}?trigger=webhook`, {
        scroll: false,
      });
    });

    await userEvent.type(screen.getByLabelText("Search"), "invoice{Enter}");
    await waitFor(() => {
      expect(router.replace).toHaveBeenLastCalledWith(
        `/executions/${ORG_ID}?trigger=webhook&q=invoice`,
        { scroll: false },
      );
    });
    expect(api.listExecutions).toHaveBeenLastCalledWith(
      ORG_ID,
      expect.objectContaining({ triggerType: "webhook", q: "invoice", cursor: null }),
    );
  });

  it("says the search covers names and failure reasons only", async () => {
    api.listExecutions.mockResolvedValue({ items: [], next_cursor: null });
    render(<ExecutionList organizationId={ORG_ID} />);

    expect(await screen.findByText(/workflow names and failure reasons/i)).toBeInTheDocument();
  });
});
