import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

const router = vi.hoisted(() => ({ replace: vi.fn(), push: vi.fn() }));
vi.mock("next/navigation", () => ({ useRouter: () => router }));

import { ApiError, type WorkflowSummary } from "@/lib/apiClient";

import { WorkflowsScreen, type WorkflowsApi } from "./WorkflowsScreen";

const ORG = "11111111-1111-4111-8111-111111111111";
const workflow = (
  id: string,
  name: string,
  description: string | null = null,
): WorkflowSummary => ({
  id,
  project_id: "p1",
  name,
  description,
  archived_at: null,
});

function fakeApi(
  workflows: WorkflowSummary[] = [],
  runs = new Map<string, { status: "COMPLETED" | "FAILED"; at: string }>(),
): WorkflowsApi & { [K in keyof WorkflowsApi]: ReturnType<typeof vi.fn> } {
  return {
    list: vi.fn().mockResolvedValue(workflows),
    create: vi.fn().mockResolvedValue(workflow("new-id", "Created")),
    lastRuns: vi.fn().mockResolvedValue(runs),
    remove: vi.fn().mockResolvedValue(undefined),
    restore: vi.fn().mockResolvedValue(undefined),
  };
}

beforeEach(() => {
  router.push.mockReset();
  router.replace.mockReset();
});

describe("WorkflowsScreen", () => {
  it("lists each workflow linking to the editor, with its last run when there is one", async () => {
    const api = fakeApi(
      [workflow("w1", "Nightly sync", "Copies orders"), workflow("w2", "Digest")],
      new Map([["w1", { status: "FAILED" as const, at: "2026-12-01T10:00:00Z" }]]),
    );
    render(<WorkflowsScreen organizationId={ORG} api={api} />);

    const list = await screen.findByRole("list", { name: "Workflows" });
    const sync = within(list).getByRole("link", { name: /Nightly sync/ });
    expect(sync).toHaveAttribute("href", `/editor/${ORG}/w1`);
    expect(within(list).getByText("Copies orders")).toBeInTheDocument();
    expect(await within(list).findByText("Failed")).toBeInTheDocument();
    expect(within(list).getByText("Never run")).toBeInTheDocument();
    expect(within(list).getByRole("button", { name: "Export Digest" })).toBeInTheDocument();
  });

  it("shows placeholders, not 'Loading…' text, while the list loads", () => {
    const api = fakeApi();
    api.list.mockReturnValue(new Promise(() => undefined));
    const { container } = render(<WorkflowsScreen organizationId={ORG} api={api} />);
    expect(container.querySelector("[aria-busy='true']")).not.toBeNull();
    expect(screen.queryByText(/Loading…|Loading\.\.\./)).toBeNull();
  });

  it("an empty list offers a template, AI and a blank start", async () => {
    render(<WorkflowsScreen organizationId={ORG} api={fakeApi()} />);

    const list = await screen.findByRole("list", { name: "Workflows" });
    expect(within(list).getByText("Create your first workflow")).toBeInTheDocument();
    expect(within(list).getByRole("link", { name: "Create from template" })).toHaveAttribute(
      "href",
      "/templates",
    );
    expect(within(list).getByRole("button", { name: "Build with AI" })).toBeInTheDocument();
  });

  it("creates a workflow by name and opens it in the editor", async () => {
    const api = fakeApi();
    render(<WorkflowsScreen organizationId={ORG} api={api} />);
    await screen.findByRole("list", { name: "Workflows" });

    await userEvent.type(screen.getByLabelText("New workflow name"), "  Orders  ");
    await userEvent.click(screen.getByRole("button", { name: "Create workflow" }));

    expect(api.create).toHaveBeenCalledWith(ORG, "Orders");
    await waitFor(() => {
      expect(router.push).toHaveBeenCalledWith(`/editor/${ORG}/new-id`);
    });
  });

  it("Build with AI asks for a name, then opens the editor with the assistant", async () => {
    const api = fakeApi();
    render(<WorkflowsScreen organizationId={ORG} api={api} />);
    const list = await screen.findByRole("list", { name: "Workflows" });

    await userEvent.click(within(list).getByRole("button", { name: "Build with AI" }));
    expect(screen.getByLabelText("New workflow name")).toHaveFocus();
    await userEvent.type(screen.getByLabelText("New workflow name"), "Inbox triage");
    await userEvent.click(screen.getByRole("button", { name: "Create and open assistant" }));

    await waitFor(() => {
      expect(router.push).toHaveBeenCalledWith(`/editor/${ORG}/new-id?assistant=open`);
    });
  });

  it("explains a failed create with what to do next", async () => {
    const api = fakeApi();
    api.create.mockRejectedValue(new ApiError(409, "dup"));
    render(<WorkflowsScreen organizationId={ORG} api={api} />);
    await screen.findByRole("list", { name: "Workflows" });

    await userEvent.type(screen.getByLabelText("New workflow name"), "Dup");
    await userEvent.click(screen.getByRole("button", { name: "Create workflow" }));

    expect(await screen.findByRole("alert")).toHaveTextContent(/choose a different name/i);
  });

  it("a failed load says so and offers Try again", async () => {
    const api = fakeApi([workflow("w1", "Back again")]);
    api.list.mockRejectedValueOnce(new ApiError(502, "x"));
    render(<WorkflowsScreen organizationId={ORG} api={api} />);

    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("Workflows could not be loaded");
    await userEvent.click(within(alert).getByRole("button", { name: "Try again" }));
    expect(await screen.findByRole("link", { name: /Back again/ })).toBeInTheDocument();
  });

  it("sends a signed-out visitor to the login page", async () => {
    const api = fakeApi();
    api.list.mockRejectedValue(new ApiError(401, "x"));
    render(<WorkflowsScreen organizationId={ORG} api={api} />);
    await waitFor(() => {
      expect(router.replace).toHaveBeenCalledWith("/login");
    });
  });

  it("filters the list by name once there are several workflows", async () => {
    const names = ["Alpha", "Beta", "Gamma", "Delta", "Epsilon", "Zeta"];
    render(
      <WorkflowsScreen
        organizationId={ORG}
        api={fakeApi(names.map((n, i) => workflow(`w${String(i)}`, n)))}
      />,
    );
    await screen.findByRole("link", { name: /Alpha/ });

    await userEvent.type(screen.getByRole("searchbox", { name: "Search workflows" }), "ta");

    const list = screen.getByRole("list", { name: "Workflows" });
    expect(within(list).getAllByRole("listitem")).toHaveLength(3); // Beta, Delta, Zeta
  });
});

describe("deleting a workflow", () => {
  const two = () => fakeApi([workflow("w1", "Nightly sync"), workflow("w2", "Digest")]);

  it("asks first, then removes it and offers Undo", async () => {
    const user = userEvent.setup();
    const api = two();
    render(<WorkflowsScreen organizationId={ORG} api={api} />);
    const list = await screen.findByRole("list", { name: "Workflows" });

    await user.click(within(list).getByRole("button", { name: "Delete Digest" }));
    const confirm = screen.getByRole("group", { name: "Delete Digest?" });
    expect(confirm).toHaveTextContent(/past runs stay in execution history/i);
    expect(api.remove).not.toHaveBeenCalled();

    await user.click(within(confirm).getByRole("button", { name: "Delete" }));

    expect(api.remove).toHaveBeenCalledWith(ORG, "w2");
    await waitFor(() => {
      expect(within(list).queryByRole("link", { name: /Digest/ })).not.toBeInTheDocument();
    });
    expect(within(list).getByRole("link", { name: /Nightly sync/ })).toBeInTheDocument();
    expect(screen.getByRole("status")).toHaveTextContent("Deleted Digest");

    await user.click(screen.getByRole("button", { name: "Undo" }));
    expect(api.restore).toHaveBeenCalledWith(ORG, "w2");
    expect(await within(list).findByRole("link", { name: /Digest/ })).toBeInTheDocument();
  });

  it("Cancel keeps the workflow", async () => {
    const user = userEvent.setup();
    const api = two();
    render(<WorkflowsScreen organizationId={ORG} api={api} />);
    const list = await screen.findByRole("list", { name: "Workflows" });

    await user.click(within(list).getByRole("button", { name: "Delete Digest" }));
    await user.click(
      within(screen.getByRole("group", { name: "Delete Digest?" })).getByRole("button", {
        name: "Cancel",
      }),
    );

    expect(api.remove).not.toHaveBeenCalled();
    expect(within(list).getByRole("link", { name: /Digest/ })).toBeInTheDocument();
  });

  it("explains a refusal and keeps the workflow listed", async () => {
    const user = userEvent.setup();
    const api = two();
    api.remove.mockRejectedValue(new ApiError(403, "forbidden"));
    render(<WorkflowsScreen organizationId={ORG} api={api} />);
    const list = await screen.findByRole("list", { name: "Workflows" });

    await user.click(within(list).getByRole("button", { name: "Delete Digest" }));
    await user.click(
      within(screen.getByRole("group", { name: "Delete Digest?" })).getByRole("button", {
        name: "Delete",
      }),
    );

    expect(await screen.findByRole("alert")).toHaveTextContent(/not allowed to delete/i);
    expect(within(list).getByRole("link", { name: /Digest/ })).toBeInTheDocument();
  });
});
