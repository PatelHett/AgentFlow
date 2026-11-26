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
    saveDraft: vi.fn(),
    publishAgent: vi.fn(),
    restoreVersion: vi.fn(),
    archiveAgent: vi.fn(),
    runPlayground: vi.fn(),
  };
});
const me = vi.hoisted(() => ({ role: "editor" }));
vi.mock("@/lib/apiClient", () => ({
  getMe: () =>
    Promise.resolve({
      user_id: "u",
      email: "e@x.y",
      display_name: "E",
      memberships: [{ organization_id: "org", organization_name: "Org", role: me.role }],
    }),
}));

const mocked = vi.mocked(api);

function agent(overrides: Partial<api.AgentDto> = {}): api.AgentDto {
  return {
    id: "a1",
    name: "Triage",
    description: "",
    status: "active",
    revision: 1,
    draft: newSettings("Triage"),
    latest_version: null,
    created_at: "2030-01-01T00:00:00Z",
    updated_at: "2030-01-01T00:00:00Z",
    ...overrides,
  };
}

const catalogue: api.ToolDto[] = [
  {
    name: "text.transform",
    description: "Transform text",
    enabled: true,
    requires_approval: false,
    sensitive: false,
    side_effects: "none",
  },
  {
    name: "http.request",
    description: "Call a URL",
    enabled: false,
    requires_approval: false,
    sensitive: true,
    side_effects: "write",
  },
];

beforeEach(() => {
  vi.clearAllMocks();
  me.role = "editor";
  mocked.getAgent.mockResolvedValue(agent());
  mocked.listVersions.mockResolvedValue([]);
  mocked.listDelegateOptions.mockResolvedValue([]);
  mocked.listTools.mockResolvedValue(catalogue);
});

async function open() {
  render(<AgentScreen organizationId="org" agentId="a1" />);
  await screen.findByRole("heading", { name: "Triage" });
}

describe("AgentScreen", () => {
  it("shows the sections in order: basic info, prompt, model, tools, limits, mode, playground", async () => {
    await open();

    const headings = screen
      .getAllByRole("heading", { level: 2 })
      .map((h) => h.textContent)
      .filter((t) => t !== "Tools");
    expect(headings).toEqual([
      "Basic info",
      "System prompt",
      "Model",
      "Execution limits",
      "Playground",
    ]);
    expect(screen.getByRole("group", { name: "Tool permissions" })).toBeInTheDocument();
    expect(screen.getByRole("group", { name: "Execution mode" })).toBeInTheDocument();
    expect(screen.getByRole("radio", { name: /Approval \(default\)/ })).toBeChecked();
  });

  it("offers the Step token budget and the Evaluator requirements (ADR-027)", async () => {
    mocked.saveDraft.mockResolvedValue(agent({ revision: 2 }));
    await open();
    const user = userEvent.setup();

    const budget = screen.getByRole("spinbutton", { name: "Step token budget (optional)" });
    expect(budget).toHaveValue(null); // not set: the Step is bounded by calls, time and attempts
    expect(screen.getByText(/Evaluator.*delegation depth 0.*Sensitive Tool/s)).toBeInTheDocument();

    await user.type(budget, "4000");
    await user.click(screen.getByRole("button", { name: "Save Draft" }));

    await waitFor(() => {
      expect(mocked.saveDraft).toHaveBeenCalledTimes(1);
    });
    const saved = mocked.saveDraft.mock.calls[0]?.[2];
    expect(saved?.limits.max_tokens).toBe(4000);
  });

  it("saves the Draft with the revision it read and marks it saved", async () => {
    mocked.saveDraft.mockResolvedValue(
      agent({ revision: 2, draft: { ...newSettings("Triage"), system_prompt: "New prompt" } }),
    );
    await open();
    const user = userEvent.setup();

    const prompt = screen.getByRole("textbox", { name: "System prompt" });
    await user.clear(prompt);
    await user.type(prompt, "New prompt");
    expect(screen.getByRole("status")).toHaveTextContent("Unsaved changes");
    await user.click(screen.getByRole("button", { name: "Save Draft" }));

    await waitFor(() => {
      expect(mocked.saveDraft).toHaveBeenCalledWith(
        "org",
        "a1",
        expect.objectContaining({ system_prompt: "New prompt" }),
        1,
      );
    });
    expect(await screen.findByText(/Draft saved/)).toBeInTheDocument();
    expect(screen.getByRole("status")).toHaveTextContent("All changes saved");
  });

  it("says someone else changed the Agent on a 409 and offers a reload", async () => {
    mocked.saveDraft.mockRejectedValue(new api.AgentApiError(409, "draft_conflict", [], "x"));
    await open();
    const user = userEvent.setup();

    await user.type(screen.getByRole("textbox", { name: "Name" }), "!");
    await user.click(screen.getByRole("button", { name: "Save Draft" }));

    expect(await screen.findByText("Someone else changed this Agent; reload.")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Reload" })).toBeInTheDocument();
  });

  it("publishes the saved Draft with a change note and shows the new version", async () => {
    mocked.publishAgent.mockResolvedValue({
      id: "v1",
      agent_id: "a1",
      version: 1,
      config: newSettings("Triage"),
      published_by_id: "u",
      change_note: "first",
      created_at: "2030-01-01T00:00:00Z",
      prompt_diff: null,
    });
    await open();
    const user = userEvent.setup();

    await user.type(screen.getByLabelText("Change note (optional)"), "first");
    await user.click(screen.getByRole("button", { name: "Publish" }));

    await waitFor(() => {
      expect(mocked.publishAgent).toHaveBeenCalledWith("org", "a1", "first");
    });
    expect(await screen.findByText("Published version 1.")).toBeInTheDocument();
  });

  it("explains a refused publish in plain language", async () => {
    mocked.publishAgent.mockRejectedValue(
      new api.AgentApiError(422, "TOOL_NOT_GRANTED", ["http.request"], "refused"),
    );
    await open();

    await userEvent.setup().click(screen.getByRole("button", { name: "Publish" }));

    expect(await screen.findByRole("alert")).toHaveTextContent(
      "Not granted to this organization: http.request. Ask an Admin to enable it.",
    );
  });

  it("blocks Publish for a Sensitive Tool in Autonomous mode", async () => {
    mocked.getAgent.mockResolvedValue(
      agent({
        draft: {
          ...newSettings("Triage"),
          allowed_tools: ["http.request"],
          execution_mode: "autonomous",
        },
      }),
    );
    await open();

    expect(screen.getByRole("button", { name: "Publish" })).toBeDisabled();
    expect(screen.getAllByRole("alert")[0]).toHaveTextContent(/Autonomous mode cannot use/);
  });

  it("restores a version into the Draft and says history is untouched", async () => {
    const config = { ...newSettings("Triage"), system_prompt: "Old prompt" };
    mocked.listVersions.mockResolvedValue([
      {
        id: "v1",
        agent_id: "a1",
        version: 1,
        config,
        published_by_id: "u",
        change_note: null,
        created_at: "2030-01-01T00:00:00Z",
        prompt_diff: null,
      },
    ]);
    mocked.restoreVersion.mockResolvedValue(agent({ revision: 2, draft: config }));
    await open();

    await userEvent.setup().click(screen.getByRole("button", { name: "Restore version 1" }));

    expect(await screen.findByText(/Version 1 was copied into the Draft/)).toBeInTheDocument();
    expect(screen.getByRole("textbox", { name: "System prompt" })).toHaveValue("Old prompt");
  });

  it("warns when the prompt looks like it contains a secret", async () => {
    mocked.getAgent.mockResolvedValue(
      agent({
        draft: { ...newSettings("Triage"), system_prompt: "use password: hunter2hunter2 now" },
      }),
    );
    await open();

    expect(screen.getByRole("alert")).toHaveTextContent(/contains a secret/);
  });

  it("is read-only for a Viewer: no actions, inputs disabled", async () => {
    me.role = "viewer";
    await open();

    expect(screen.getByText(/read-only access/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Publish" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Save Draft" })).not.toBeInTheDocument();
    expect(screen.getByRole("textbox", { name: "Name" })).toBeDisabled();
  });

  it("cannot publish an archived Agent", async () => {
    mocked.getAgent.mockResolvedValue(agent({ status: "archived" }));
    await open();

    expect(screen.getByRole("status")).toHaveTextContent("Archived");
    expect(screen.getByRole("button", { name: "Publish" })).toBeDisabled();
  });
});
