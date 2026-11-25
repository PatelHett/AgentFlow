import { fireEvent, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import { DRAG_MIME, NodePalette } from "./NodePalette";

describe("NodePalette", () => {
  it("offers the five node categories as labelled groups", () => {
    render(<NodePalette onAdd={vi.fn()} />);

    const names = ["Triggers", "AI Agents", "Actions", "Conditions", "Approvals"];
    for (const name of names) {
      expect(screen.getByRole("group", { name })).toBeInTheDocument();
    }
  });

  it("lists node types under their category", () => {
    render(<NodePalette onAdd={vi.fn()} />);

    const triggers = screen.getByRole("group", { name: "Triggers" });
    expect(within(triggers).getByRole("button", { name: /manual trigger/i })).toBeInTheDocument();
    expect(within(triggers).getByRole("button", { name: /schedule trigger/i })).toBeInTheDocument();
    const approvals = screen.getByRole("group", { name: "Approvals" });
    expect(within(approvals).getByRole("button", { name: /human approval/i })).toBeInTheDocument();
  });

  it("adds a node with the keyboard or a click, so dragging is never required", async () => {
    const onAdd = vi.fn();
    const user = userEvent.setup();
    render(<NodePalette onAdd={onAdd} />);

    const http = screen.getByRole("button", { name: /http request/i });
    http.focus();
    await user.keyboard("{Enter}");
    await user.click(http);

    expect(onAdd).toHaveBeenCalledTimes(2);
    expect(onAdd).toHaveBeenCalledWith("action.http");
  });

  it("starts a drag carrying the node type", () => {
    render(<NodePalette onAdd={vi.fn()} />);
    const setData = vi.fn();

    fireEvent.dragStart(screen.getByRole("button", { name: /llm agent/i }), {
      dataTransfer: { setData, effectAllowed: "" },
    });

    expect(setData).toHaveBeenCalledWith(DRAG_MIME, "agent.llm");
  });
});
