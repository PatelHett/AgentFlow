import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import { BundleApiError, type CloneReport, type TemplatesApi } from "@/features/bundles/api";
import { TemplateGallery } from "./TemplateGallery";

const REPORT: CloneReport = {
  workflow_id: "wf9",
  workflow_name: "Unread Message Summary",
  version_number: 1,
  required_tools: [{ name: "mailbox.read", registered: true, granted: false }],
  items: [
    {
      kind: "tool_not_granted",
      name: "mailbox.read",
      message: "mailbox.read is not granted: ask.",
    },
    { kind: "connection_unbound", name: "read", message: "Node 'read' needs a Connection." },
  ],
  warnings: [],
};

function fakeApi(): TemplatesApi {
  return {
    list: vi.fn().mockResolvedValue({
      builtin: [
        {
          kind: "built-in",
          id: "unread-message-summary",
          title: "Unread Message Summary",
          description: "Summarise unread Messages.",
          template_version: 1,
          requires: { tools: ["mailbox.read"], connections: ["mailbox"] },
          published: true,
        },
      ],
      organization: [
        {
          kind: "organization",
          id: "t1",
          title: "Our digest",
          description: "",
          template_version: null,
          requires: { tools: [], connections: [] },
          published: false,
        },
      ],
    }),
    listProjects: vi.fn().mockResolvedValue([{ id: "p1", name: "General" }]),
    cloneBuiltin: vi.fn().mockResolvedValue(REPORT),
    cloneOrganization: vi.fn().mockResolvedValue(REPORT),
    setPublished: vi.fn().mockResolvedValue(undefined),
    remove: vi.fn().mockResolvedValue(undefined),
    create: vi.fn().mockResolvedValue(undefined),
    listWorkflows: vi.fn().mockResolvedValue([{ id: "w1", name: "Digest" }]),
  };
}

describe("TemplateGallery", () => {
  it("clones a built-in Template and reports what is missing, with a link to the editor", async () => {
    const api = fakeApi();
    render(<TemplateGallery organizationId="o1" role="editor" api={api} />);
    await screen.findByText("Unread Message Summary");
    const user = userEvent.setup();

    await user.click(screen.getByRole("button", { name: "Clone Unread Message Summary" }));

    expect(api.cloneBuiltin).toHaveBeenCalledWith("o1", "unread-message-summary", "p1");
    expect(await screen.findByText(/mailbox.read is not granted/)).toBeInTheDocument();
    expect(screen.getByText(/Node 'read' needs a Connection/)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Open in the editor" })).toHaveAttribute(
      "href",
      "/editor/o1/wf9",
    );
  });

  it("lets a Viewer browse but not clone", async () => {
    render(<TemplateGallery organizationId="o1" role="viewer" api={fakeApi()} />);
    await screen.findByText("Unread Message Summary");

    expect(screen.queryByRole("button", { name: /^Clone/ })).not.toBeInTheDocument();
  });

  it("shows publish, unpublish and delete to an Admin only", async () => {
    const api = fakeApi();
    const { unmount } = render(<TemplateGallery organizationId="o1" role="admin" api={api} />);
    await screen.findByText("Our digest");
    const user = userEvent.setup();

    await user.click(screen.getByRole("button", { name: "Publish Our digest" }));
    expect(api.setPublished).toHaveBeenCalledWith("o1", "t1", true);
    await user.click(screen.getByRole("button", { name: "Delete Our digest" }));
    expect(api.remove).toHaveBeenCalledWith("o1", "t1");
    unmount();

    render(<TemplateGallery organizationId="o1" role="editor" api={fakeApi()} />);
    await screen.findByText("Unread Message Summary");
    expect(screen.queryByRole("button", { name: /^Publish/ })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /^Delete/ })).not.toBeInTheDocument();
  });

  it("saves a workflow as an organization Template (Admin)", async () => {
    const api = fakeApi();
    render(<TemplateGallery organizationId="o1" role="owner" api={api} />);
    await screen.findByText("Our digest");
    const user = userEvent.setup();

    await user.selectOptions(screen.getByLabelText("Workflow to save"), "w1");
    await user.type(screen.getByLabelText("Template name"), "From digest");
    await user.click(screen.getByRole("button", { name: "Save as Template" }));

    expect(api.create).toHaveBeenCalledWith("o1", {
      workflow_id: "w1",
      name: "From digest",
      description: "",
    });
  });

  it("explains a refused clone", async () => {
    const api = fakeApi();
    api.cloneBuiltin = vi
      .fn()
      .mockRejectedValue(new BundleApiError(422, "clone_validation_failed", [], [], "x"));
    render(<TemplateGallery organizationId="o1" role="editor" api={api} />);
    await screen.findByText("Unread Message Summary");

    await userEvent.click(screen.getByRole("button", { name: "Clone Unread Message Summary" }));

    const alert = await screen.findByRole("alert");
    expect(within(alert).getByText(/could not be cloned/)).toBeInTheDocument();
  });
});
