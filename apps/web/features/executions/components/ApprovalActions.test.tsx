import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import { ApiError } from "@/lib/apiClient";

import { ApprovalActions, type ApprovalsApi } from "./ApprovalActions";

const pending = {
  id: "ap-1",
  execution_id: "ex-1",
  node_id: "remember",
  status: "pending",
  kind: "tool_call",
  tool: "memory.write",
  requested_action: { tool: "memory.write", arguments: { key: "people", value: "<b>hi</b>" } },
  expires_at: "2030-01-01T00:00:00Z",
};

function fakeApi(overrides: Partial<ApprovalsApi> = {}): ApprovalsApi {
  return {
    pending: vi.fn(() => Promise.resolve([pending, { ...pending, id: "other", node_id: "x" }])),
    decide: vi.fn(() => Promise.resolve()),
    ...overrides,
  };
}

const renderIt = (api: ApprovalsApi, onDecided = vi.fn()) =>
  render(
    <ApprovalActions
      organizationId="o1"
      executionId="ex-1"
      nodeId="remember"
      api={api}
      onDecided={onDecided}
    />,
  );

describe("ApprovalActions", () => {
  it("shows what is asked as plain text and approves it", async () => {
    const api = fakeApi();
    const onDecided = vi.fn();
    renderIt(api, onDecided);

    expect((await screen.findAllByText(/memory\.write/)).length).toBeGreaterThan(0);
    expect(screen.getByText(/<b>hi<\/b>/)).toBeInTheDocument(); // untrusted: text, never markup
    await userEvent.click(screen.getByRole("button", { name: "Approve" }));

    expect(api.decide).toHaveBeenCalledWith("o1", "ap-1", "approve");
    expect(onDecided).toHaveBeenCalled();
    expect(await screen.findByText(/Approved/)).toBeInTheDocument();
  });

  it("rejects it", async () => {
    const api = fakeApi();
    renderIt(api);
    await userEvent.click(await screen.findByRole("button", { name: "Reject" }));
    expect(api.decide).toHaveBeenCalledWith("o1", "ap-1", "reject");
  });

  it("explains a missing permission", async () => {
    const api = fakeApi({ decide: vi.fn(() => Promise.reject(new ApiError(403, "no"))) });
    renderIt(api);
    await userEvent.click(await screen.findByRole("button", { name: "Approve" }));
    expect(await screen.findByRole("alert")).toHaveTextContent(
      /started this run.*another Admin or Owner/i,
    );
  });

  it("says separation of duties when that is why the 403 came", async () => {
    const refused = new ApiError(403, "forbidden", {
      detail: "forbidden",
      code: "separation_of_duties",
    });
    renderIt(fakeApi({ decide: vi.fn(() => Promise.reject(refused)) }));
    await userEvent.click(await screen.findByRole("button", { name: "Approve" }));
    expect(await screen.findByRole("alert")).toHaveTextContent(/separation of duties/i);
  });

  it("says so when no pending request matches the step", async () => {
    renderIt(fakeApi({ pending: vi.fn(() => Promise.resolve([])) }));
    expect(await screen.findByText(/no pending approval/i)).toBeInTheDocument();
  });
});
