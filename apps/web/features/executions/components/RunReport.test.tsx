import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { EXECUTION_ID, ORG_ID, step } from "../model/fixtures";

const api = vi.hoisted(() => ({ getStepDetail: vi.fn(), getStepPayload: vi.fn() }));
vi.mock("../api", () => api);

import type { ApprovalsApi } from "./ApprovalActions";
import { RunReport } from "./RunReport";

const steps = [
  step({ node_id: "start", status: "COMPLETED" }),
  step({ node_id: "fetch", status: "FAILED", failure_reason: "boom" }),
];

beforeEach(() => {
  api.getStepDetail.mockReturnValue(new Promise(() => undefined));
});

describe("RunReport selection", () => {
  it("marks the selected node's card and scrolls it into view when asked", () => {
    const scroll = vi.fn();
    Element.prototype.scrollIntoView = scroll;
    render(
      <RunReport
        organizationId={ORG_ID}
        executionId={EXECUTION_ID}
        steps={steps}
        selectedNodeId="fetch"
        scrollToSelected
        onSelectNode={vi.fn()}
      />,
    );
    const card = screen.getByRole("listitem", { name: "Step fetch" });
    expect(card).toHaveAttribute("aria-current", "true");
    expect(screen.getByRole("listitem", { name: "Step start" })).not.toHaveAttribute(
      "aria-current",
    );
    expect(scroll).toHaveBeenCalledTimes(1);
    expect(scroll.mock.contexts[0]).toBe(card);
  });

  it("does not scroll when the selection came from the report itself", () => {
    const scroll = vi.fn();
    Element.prototype.scrollIntoView = scroll;
    render(
      <RunReport
        organizationId={ORG_ID}
        executionId={EXECUTION_ID}
        steps={steps}
        selectedNodeId="fetch"
        onSelectNode={vi.fn()}
      />,
    );
    expect(scroll).not.toHaveBeenCalled();
  });

  it("selects a node from its card and from the Show on graph button", async () => {
    const user = userEvent.setup();
    const onSelect = vi.fn();
    const onShow = vi.fn();
    render(
      <RunReport
        organizationId={ORG_ID}
        executionId={EXECUTION_ID}
        steps={steps}
        selectedNodeId={null}
        onSelectNode={onSelect}
        onShowOnGraph={onShow}
      />,
    );
    const card = screen.getByRole("listitem", { name: "Step start" });
    await user.click(within(card).getByRole("heading", { name: "start" }));
    expect(onSelect).toHaveBeenCalledWith("start");

    await user.click(
      within(screen.getByRole("listitem", { name: "Step fetch" })).getByRole("button", {
        name: "Show fetch on graph",
      }),
    );
    expect(onShow).toHaveBeenCalledWith("fetch");
  });

  it("has no graph affordance when no graph is shown", () => {
    render(<RunReport organizationId={ORG_ID} executionId={EXECUTION_ID} steps={steps} />);
    expect(screen.queryByRole("button", { name: /on graph/ })).not.toBeInTheDocument();
  });
});

describe("RunReport approvals", () => {
  it("offers Approve and Reject on a Step that waits for approval, and only there", async () => {
    const approvals: ApprovalsApi = {
      pending: vi.fn(() =>
        Promise.resolve([
          {
            id: "ap",
            execution_id: "ex",
            node_id: "remember",
            kind: "tool_call",
            tool: "memory.write",
            requested_action: {},
            expires_at: "2030-01-01T00:00:00Z",
          },
        ]),
      ),
      decide: vi.fn(() => Promise.resolve()),
    };
    render(
      <RunReport
        organizationId="o"
        executionId="ex"
        approvals={approvals}
        steps={[
          step({ node_id: "brief" }),
          step({ node_id: "remember", status: "WAITING_APPROVAL", finished_at: null }),
        ]}
      />,
    );

    expect(await screen.findByRole("button", { name: "Approve" })).toBeInTheDocument();
    expect(screen.getAllByRole("region", { name: "Approval" })).toHaveLength(1);
  });
});

describe("RunReport names", () => {
  it("titles a card with the node's name and keeps its id beside it", () => {
    render(
      <RunReport
        organizationId={ORG_ID}
        executionId={EXECUTION_ID}
        steps={steps}
        nodeLabels={{ fetch: "Fetch the page" }}
      />,
    );
    const card = screen.getByRole("listitem", { name: "Step fetch" });
    expect(within(card).getByRole("heading", { name: "Fetch the page" })).toBeInTheDocument();
    expect(within(card).getByText("fetch")).toBeInTheDocument();
    const plain = screen.getByRole("listitem", { name: "Step start" });
    expect(within(plain).getByRole("heading", { name: "start" })).toBeInTheDocument();
  });
});
