import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import { ApiError } from "@/lib/apiClient";

import type { ApprovalItem, ApprovalsInboxApi } from "./api";
import { ApprovalsScreen } from "./ApprovalsScreen";

const NOW = new Date("2030-01-01T12:00:00Z");

function item(overrides: Partial<ApprovalItem> = {}): ApprovalItem {
  return {
    id: "ap-1",
    execution_id: "ex-1",
    node_id: "send_reply",
    node_label: "Send the reply",
    workflow_id: "wf-1",
    workflow_name: "Support inbox",
    status: "pending",
    kind: "tool_call",
    tool: "gmail.send",
    requested_action: {
      kind: "tool_call",
      tool: "gmail.send",
      arguments: { to: "a@example.com", body: "<img src=x onerror=alert(1)> hello" },
    },
    created_at: "2030-01-01T11:55:00Z",
    expires_at: "2030-01-01T13:00:00Z",
    decided_at: null,
    ...overrides,
  };
}

function fakeApi(overrides: Partial<ApprovalsInboxApi> = {}): ApprovalsInboxApi {
  return {
    list: vi.fn((_org: string, status: "pending" | "decided") =>
      Promise.resolve(
        status === "pending"
          ? [item()]
          : [
              item({
                id: "ap-2",
                status: "rejected",
                workflow_name: "Billing",
                decided_at: "2030-01-01T11:00:00Z",
              }),
            ],
      ),
    ),
    decide: vi.fn(() => Promise.resolve()),
    settings: vi.fn(() => Promise.resolve({ owners_may_self_approve: false })),
    updateSettings: vi.fn((_org: string, next: boolean) =>
      Promise.resolve({ owners_may_self_approve: next }),
    ),
    ...overrides,
  };
}

const renderIt = (api: ApprovalsInboxApi, role = "owner") =>
  render(<ApprovalsScreen organizationId="org-1" role={role} api={api} now={() => NOW} />);

describe("ApprovalsScreen", () => {
  it("lists what is pending with its workflow, step, tool, times and a link to the run", async () => {
    const api = fakeApi();
    renderIt(api);

    const row = await screen.findByRole("listitem", { name: /Support inbox/ });
    expect(api.list).toHaveBeenCalledWith("org-1", "pending");
    expect(within(row).getByText("Send the reply")).toBeInTheDocument();
    expect(within(row).getByText("send_reply")).toBeInTheDocument();
    expect(within(row).getByText("gmail.send")).toBeInTheDocument();
    expect(within(row).getByText(/5 min ago/)).toBeInTheDocument();
    expect(within(row).getByText(/in 1 h/)).toBeInTheDocument();
    expect(within(row).getByRole("link", { name: "Open run" })).toHaveAttribute(
      "href",
      "/executions/org-1/ex-1",
    );
  });

  it("shows the requested action as plain text, and in full on demand", async () => {
    renderIt(fakeApi());
    const row = await screen.findByRole("listitem", { name: /Support inbox/ });

    // untrusted: the markup is text, never an element
    expect(within(row).getByText(/<img src=x onerror=alert\(1\)>/)).toBeInTheDocument();
    expect(row.querySelector("img")).toBeNull();
    await userEvent.click(within(row).getByRole("button", { name: "Show full request" }));
    expect(within(row).getByLabelText("Requested action")).toHaveTextContent(
      /"to": "a@example.com"/,
    );
  });

  it("approves a request and takes it off the pending list", async () => {
    const api = fakeApi();
    renderIt(api);
    const row = await screen.findByRole("listitem", { name: /Support inbox/ });

    await userEvent.click(within(row).getByRole("button", { name: "Approve" }));

    expect(api.decide).toHaveBeenCalledWith("org-1", "ap-1", "approve");
    expect(await screen.findByRole("status")).toHaveTextContent(/Approved.*Support inbox/);
    expect(screen.queryByRole("listitem", { name: /Support inbox/ })).toBeNull();
  });

  it("rejects a request", async () => {
    const api = fakeApi();
    renderIt(api);
    const row = await screen.findByRole("listitem", { name: /Support inbox/ });

    await userEvent.click(within(row).getByRole("button", { name: "Reject" }));

    expect(api.decide).toHaveBeenCalledWith("org-1", "ap-1", "reject");
    expect(await screen.findByRole("status")).toHaveTextContent(/Rejected/);
  });

  it("says separation of duties when the requester may not approve", async () => {
    const refused = new ApiError(403, "forbidden", {
      detail: "forbidden",
      code: "separation_of_duties",
    });
    renderIt(fakeApi({ decide: vi.fn(() => Promise.reject(refused)) }));
    const row = await screen.findByRole("listitem", { name: /Support inbox/ });

    await userEvent.click(within(row).getByRole("button", { name: "Approve" }));

    expect(await within(row).findByRole("alert")).toHaveTextContent(/separation of duties/i);
    expect(screen.getByRole("listitem", { name: /Support inbox/ })).toBeInTheDocument();
  });

  it("explains a request that was already decided or expired", async () => {
    renderIt(fakeApi({ decide: vi.fn(() => Promise.reject(new ApiError(409, "conflict"))) }));
    const row = await screen.findByRole("listitem", { name: /Support inbox/ });

    await userEvent.click(within(row).getByRole("button", { name: "Reject" }));

    expect(await within(row).findByRole("alert")).toHaveTextContent(
      /already decided or has expired/,
    );
  });

  it("says nothing waits when the pending list is empty", async () => {
    renderIt(fakeApi({ list: vi.fn(() => Promise.resolve([])) }));
    expect(await screen.findByText("Nothing waits for you")).toBeInTheDocument();
  });

  it("shows decided requests on the Decided tab, without decision buttons", async () => {
    const api = fakeApi();
    renderIt(api);
    await screen.findByRole("listitem", { name: /Support inbox/ });

    await userEvent.click(screen.getByRole("tab", { name: "Decided" }));

    const row = await screen.findByRole("listitem", { name: /Billing/ });
    expect(api.list).toHaveBeenCalledWith("org-1", "decided");
    expect(within(row).getByText("Rejected")).toBeInTheDocument();
    expect(within(row).queryByRole("button", { name: "Approve" })).toBeNull();
  });

  it("says why the list could not load", async () => {
    renderIt(fakeApi({ list: vi.fn(() => Promise.reject(new Error("offline"))) }));
    expect(await screen.findByRole("alert")).toHaveTextContent(/could not load/i);
  });

  it("tells an editor they can see but not decide", async () => {
    renderIt(fakeApi(), "editor");
    const row = await screen.findByRole("listitem", { name: /Support inbox/ });
    expect(within(row).queryByRole("button", { name: "Approve" })).toBeNull();
    expect(screen.getByText(/Only Admins and Owners decide/)).toBeInTheDocument();
  });

  it("tells a viewer their role cannot see approvals", async () => {
    renderIt(
      fakeApi({ list: vi.fn(() => Promise.reject(new ApiError(403, "forbidden"))) }),
      "viewer",
    );
    expect(await screen.findByRole("alert")).toHaveTextContent(/role cannot see approvals/i);
  });
});

describe("the self-approval setting", () => {
  const LABEL = "Let Owners and Admins approve runs they started";

  it("is a switch for Owners and Admins, worded plainly", async () => {
    const api = fakeApi();
    renderIt(api, "admin");

    const toggle = await screen.findByRole("checkbox", { name: LABEL });
    expect(toggle).not.toBeChecked();
    expect(screen.getByText(/Off keeps a second person in the loop/)).toBeInTheDocument();

    await userEvent.click(toggle);

    expect(api.updateSettings).toHaveBeenCalledWith("org-1", true);
    expect(await screen.findByRole("checkbox", { name: LABEL })).toBeChecked();
  });

  it("is read-only for an editor", async () => {
    renderIt(
      fakeApi({ settings: vi.fn(() => Promise.resolve({ owners_may_self_approve: true })) }),
      "editor",
    );
    expect(
      await screen.findByText(/Owners and Admins may approve runs they started/),
    ).toBeInTheDocument();
    expect(screen.queryByRole("checkbox", { name: LABEL })).toBeNull();
  });

  it("explains a failed change and keeps the old value", async () => {
    const api = fakeApi({
      updateSettings: vi.fn(() => Promise.reject(new ApiError(403, "forbidden"))),
    });
    renderIt(api, "owner");

    await userEvent.click(await screen.findByRole("checkbox", { name: LABEL }));

    expect(await screen.findByText(/setting could not be changed/i)).toBeInTheDocument();
    expect(screen.getByRole("checkbox", { name: LABEL })).not.toBeChecked();
  });
});
