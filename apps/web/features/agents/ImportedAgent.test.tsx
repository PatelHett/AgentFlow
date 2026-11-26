import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import * as api from "./agentApi";
import type * as Api from "./agentApi";
import { AgentScreen } from "./AgentScreen";
import { newSettings } from "./model";

vi.mock("./agentApi", async (importOriginal) => {
  const actual = await importOriginal<typeof Api>();
  return {
    ...actual,
    getAgent: vi.fn(),
    listVersions: vi.fn(),
    listDelegateOptions: vi.fn(),
    listTools: vi.fn(),
    publishAgent: vi.fn(),
  };
});
vi.mock("@/lib/apiClient", () => ({
  getMe: () =>
    Promise.resolve({
      user_id: "u",
      email: "e@x.y",
      display_name: "E",
      memberships: [{ organization_id: "org", organization_name: "Org", role: "editor" }],
    }),
}));

const mocked = vi.mocked(api);

function imported(unreviewed: boolean): api.AgentDto {
  return {
    id: "a1",
    name: "Summarizer",
    description: "",
    status: "active",
    revision: 1,
    draft: newSettings("Summarizer"),
    latest_version: null,
    created_at: "2030-01-01T00:00:00Z",
    updated_at: "2030-01-01T00:00:00Z",
    imported_unreviewed: unreviewed,
  };
}

beforeEach(() => {
  vi.clearAllMocks();
  mocked.listVersions.mockResolvedValue([]);
  mocked.listDelegateOptions.mockResolvedValue([]);
  mocked.listTools.mockResolvedValue([]);
  mocked.publishAgent.mockResolvedValue({
    id: "v1",
    agent_id: "a1",
    version: 1,
    config: newSettings("Summarizer"),
    published_by_id: null,
    change_note: null,
    created_at: "2030-01-01T00:00:00Z",
    prompt_diff: null,
  });
});

describe("an imported Agent (ADR-030)", () => {
  it("is flagged, and is published only with the reading confirmation", async () => {
    mocked.getAgent.mockResolvedValueOnce(imported(true)).mockResolvedValue(imported(false));
    render(<AgentScreen organizationId="org" agentId="a1" />);
    await screen.findByRole("heading", { name: "Summarizer" });

    expect(screen.getByText("Imported, review before running")).toBeInTheDocument();
    const user = userEvent.setup();
    await user.click(screen.getByRole("checkbox", { name: "I have read this system prompt" }));
    await user.click(screen.getByRole("button", { name: "Publish" }));

    await waitFor(() => {
      expect(mocked.publishAgent).toHaveBeenCalledWith("org", "a1", null, true);
    });
    await waitFor(() => {
      expect(screen.queryByText("Imported, review before running")).not.toBeInTheDocument();
    });
  });

  it("shows no flag on an ordinary Agent", async () => {
    mocked.getAgent.mockResolvedValue(imported(false));
    render(<AgentScreen organizationId="org" agentId="a1" />);
    await screen.findByRole("heading", { name: "Summarizer" });

    expect(screen.queryByText("Imported, review before running")).not.toBeInTheDocument();
  });
});
