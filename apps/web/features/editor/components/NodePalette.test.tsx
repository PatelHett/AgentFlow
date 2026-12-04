import { fireEvent, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import { AGENT_PRESETS, presetsFromTools, type ToolDescriptor } from "../model/presets";
import { DRAG_MIME, NodePalette } from "./NodePalette";

describe("NodePalette", () => {
  it("offers the five node categories as labelled groups", () => {
    render(<NodePalette onAdd={vi.fn()} />);

    const names = ["Triggers", "AI", "Tools", "Logic", "Output"];
    for (const name of names) {
      expect(screen.getByRole("group", { name })).toBeInTheDocument();
    }
  });

  it("lists node types under their category", () => {
    render(<NodePalette onAdd={vi.fn()} />);

    const triggers = screen.getByRole("group", { name: "Triggers" });
    expect(within(triggers).getByRole("button", { name: /manual trigger/i })).toBeInTheDocument();
    expect(within(triggers).getByRole("button", { name: /schedule trigger/i })).toBeInTheDocument();
    const logic = screen.getByRole("group", { name: "Logic" });
    expect(within(logic).getByRole("button", { name: /human approval/i })).toBeInTheDocument();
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

  it("offers the output node and the agent.run node (ADR-019)", () => {
    render(<NodePalette onAdd={vi.fn()} />);

    const outputs = screen.getByRole("group", { name: "Output" });
    expect(within(outputs).getByRole("button", { name: /^output/i })).toBeInTheDocument();
    const agents = screen.getByRole("group", { name: "AI" });
    expect(within(agents).getByRole("button", { name: /^agent/i })).toBeInTheDocument();
    expect(
      within(agents).getByRole("button", { name: /llm agent \(deprecated\)/i }),
    ).toBeInTheDocument();
  });

  it("filters node types by name or description as you type", async () => {
    const user = userEvent.setup();
    render(<NodePalette onAdd={vi.fn()} />);

    await user.type(screen.getByRole("searchbox", { name: /search nodes/i }), "cron");

    expect(screen.getByRole("button", { name: /schedule trigger/i })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /manual trigger/i })).not.toBeInTheDocument();
    expect(screen.queryByRole("group", { name: "Tools" })).not.toBeInTheDocument();
  });

  it("says so when nothing matches the search, and clearing it restores the list", async () => {
    const user = userEvent.setup();
    render(<NodePalette onAdd={vi.fn()} />);

    await user.type(screen.getByRole("searchbox", { name: /search nodes/i }), "zzzz");
    expect(screen.getByText(/no nodes match/i)).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: /clear search/i }));
    expect(screen.getByRole("button", { name: /http request/i })).toBeInTheDocument();
  });

  it("collapses and expands a category", async () => {
    const user = userEvent.setup();
    render(<NodePalette onAdd={vi.fn()} />);

    const toggle = screen.getByRole("button", { name: "Collapse Triggers" });
    expect(toggle).toHaveAttribute("aria-expanded", "true");
    await user.click(toggle);

    expect(screen.queryByRole("button", { name: /manual trigger/i })).not.toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Expand Triggers" }));
    expect(screen.getByRole("button", { name: /manual trigger/i })).toBeInTheDocument();
  });

  it("can be hidden to give the canvas more room", async () => {
    const user = userEvent.setup();
    render(<NodePalette onAdd={vi.fn()} />);

    await user.click(screen.getByRole("button", { name: /hide node palette/i }));
    expect(screen.queryByRole("searchbox", { name: /search nodes/i })).not.toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: /show node palette/i }));
    expect(screen.getByRole("searchbox", { name: /search nodes/i })).toBeInTheDocument();
  });

  describe("Presets", () => {
    const mailbox: ToolDescriptor = {
      name: "mailbox.read",
      description: "Read the newest messages",
      enabled: true,
      requires_approval: false,
      idempotent: false,
      side_effects: "read",
      connection_kind: "mail",
      input_schema: { type: "object", properties: {} },
      output_schema: { type: "object", properties: {} },
    };

    it("lists a preset per catalogue tool and adds it on click", async () => {
      const onAddPreset = vi.fn();
      const presets = presetsFromTools([mailbox]);
      render(<NodePalette onAdd={vi.fn()} presets={presets} onAddPreset={onAddPreset} />);

      const group = screen.getByRole("group", { name: "Presets" });
      await userEvent.setup().click(within(group).getByRole("button", { name: /mailbox reader/i }));

      expect(onAddPreset).toHaveBeenCalledWith(presets[0]);
    });

    it("shows no Presets group when the catalogue is empty", () => {
      render(<NodePalette onAdd={vi.fn()} presets={[]} onAddPreset={vi.fn()} />);

      expect(screen.queryByRole("group", { name: "Presets" })).not.toBeInTheDocument();
    });

    it("keeps the built-in Agent presets disabled until Agents are available", () => {
      const presets = [...presetsFromTools([mailbox]), ...AGENT_PRESETS];
      const { rerender } = render(
        <NodePalette onAdd={vi.fn()} presets={presets} onAddPreset={vi.fn()} />,
      );

      expect(screen.getByRole("button", { name: /summarizer/i })).toBeDisabled();
      expect(screen.getByRole("button", { name: /mailbox reader/i })).toBeEnabled();

      rerender(
        <NodePalette
          onAdd={vi.fn()}
          presets={presets}
          onAddPreset={vi.fn()}
          agentPresetsAvailable
        />,
      );
      expect(screen.getByRole("button", { name: /summarizer/i })).toBeEnabled();
    });
  });
});
