import { render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { parseStepInfo, type StepInfo } from "../model/schemas";
import { rawStep } from "../model/fixtures";

vi.mock("../api", () => ({
  getStepDetail: vi.fn(() => new Promise(() => undefined)),
  getStepPayload: vi.fn(),
}));

import type { ApprovalsApi } from "./ApprovalActions";
import { RunReport } from "./RunReport";

const step = (over: Record<string, unknown>) => parseStepInfo(rawStep(over)) as StepInfo;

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
