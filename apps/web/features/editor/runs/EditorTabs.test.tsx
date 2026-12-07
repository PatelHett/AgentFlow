import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { rawExecution } from "@/features/executions/model/fixtures";
import { parseExecutionInfo } from "@/features/executions/model/schemas";

const api = vi.hoisted(() => ({ listExecutions: vi.fn() }));
vi.mock("@/features/executions/api", () => api);

import { EditorTabs } from "./EditorTabs";

const run = parseExecutionInfo(rawExecution());

beforeEach(() => {
  api.listExecutions.mockReset();
});

describe("EditorTabs", () => {
  it("switches between the editor and the executions, marking the active tab", async () => {
    const user = userEvent.setup();
    api.listExecutions.mockResolvedValue({ items: [], next_cursor: null });
    const onChange = vi.fn();
    const { rerender } = render(
      <EditorTabs organizationId="o" workflowId="w" active="editor" onChange={onChange} />,
    );
    expect(screen.getByRole("tab", { name: "Editor" })).toHaveAttribute("aria-selected", "true");
    await user.click(screen.getByRole("tab", { name: /Executions/ }));
    expect(onChange).toHaveBeenCalledWith("executions");

    rerender(
      <EditorTabs organizationId="o" workflowId="w" active="executions" onChange={onChange} />,
    );
    expect(screen.getByRole("tab", { name: /Executions/ })).toHaveAttribute(
      "aria-selected",
      "true",
    );
    screen.getByRole("tab", { name: /Executions/ }).focus();
    await user.keyboard("{ArrowLeft}");
    expect(onChange).toHaveBeenLastCalledWith("editor");
  });

  it("offers the version history as a third tab, wrapping around with the arrow keys", async () => {
    const user = userEvent.setup();
    api.listExecutions.mockResolvedValue({ items: [], next_cursor: null });
    const onChange = vi.fn();
    render(<EditorTabs organizationId="o" workflowId="w" active="editor" onChange={onChange} />);

    await user.click(screen.getByRole("tab", { name: "Versions" }));
    expect(onChange).toHaveBeenLastCalledWith("versions");
    screen.getByRole("tab", { name: "Editor" }).focus();
    await user.keyboard("{ArrowLeft}");
    expect(onChange).toHaveBeenLastCalledWith("versions");
  });

  it("shows how many runs the workflow has", async () => {
    api.listExecutions.mockResolvedValue({ items: [run, run, run], next_cursor: null });
    render(<EditorTabs organizationId="o" workflowId="w" active="editor" onChange={vi.fn()} />);
    expect(await screen.findByRole("tab", { name: "Executions (3 runs)" })).toBeInTheDocument();
    expect(api.listExecutions).toHaveBeenCalledWith("o", { workflowId: "w", cursor: null });
  });

  it("says 50+ when there is more than one page", async () => {
    api.listExecutions.mockResolvedValue({ items: Array(50).fill(run), next_cursor: "more" });
    render(<EditorTabs organizationId="o" workflowId="w" active="editor" onChange={vi.fn()} />);
    expect(await screen.findByRole("tab", { name: "Executions (50+ runs)" })).toBeInTheDocument();
  });

  it("shows no count when it cannot be loaded", async () => {
    api.listExecutions.mockRejectedValue(new Error("down"));
    render(<EditorTabs organizationId="o" workflowId="w" active="editor" onChange={vi.fn()} />);
    await waitFor(() => {
      expect(api.listExecutions).toHaveBeenCalled();
    });
    expect(screen.getByRole("tab", { name: "Executions" })).toBeInTheDocument();
  });
});
