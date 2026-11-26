import { fireEvent, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import { buildNode } from "../model/catalog";
import { ConfigPanel } from "./ConfigPanel";

const handlers = () => ({
  onConfigChange: vi.fn(),
  onRename: vi.fn(),
  onDelete: vi.fn(),
});

const httpNode = () => buildNode("action.http", "http_1", { x: 0, y: 0 });

describe("ConfigPanel", () => {
  it("asks for a selection when no node is selected", () => {
    render(<ConfigPanel node={null} {...handlers()} />);

    expect(screen.getByText(/select a node/i)).toBeInTheDocument();
  });

  it("shows the config of the selected node as labelled fields", () => {
    render(<ConfigPanel node={httpNode()} {...handlers()} />);

    expect(screen.getByRole("combobox", { name: /method/i })).toHaveValue("GET");
    expect(screen.getByRole("textbox", { name: /url/i })).toHaveValue("");
    expect(screen.getByRole("textbox", { name: /url/i })).toBeRequired();
    expect(screen.getByRole("textbox", { name: /connection/i })).not.toBeRequired();
  });

  it("reports config edits as a patch for the node", () => {
    const h = handlers();
    render(<ConfigPanel node={httpNode()} {...h} />);

    fireEvent.change(screen.getByRole("textbox", { name: /url/i }), {
      target: { value: "https://example.com/api" },
    });
    fireEvent.change(screen.getByRole("combobox", { name: /method/i }), {
      target: { value: "POST" },
    });

    expect(h.onConfigChange).toHaveBeenCalledWith("http_1", { url: "https://example.com/api" });
    expect(h.onConfigChange).toHaveBeenCalledWith("http_1", { method: "POST" });
  });

  it("renames the node through its label", () => {
    const h = handlers();
    render(<ConfigPanel node={httpNode()} {...h} />);

    fireEvent.change(screen.getByRole("textbox", { name: /label/i }), {
      target: { value: "Fetch orders" },
    });

    expect(h.onRename).toHaveBeenCalledWith("http_1", "Fetch orders");
  });

  it("shows the typed input and output contract of the node", () => {
    render(<ConfigPanel node={httpNode()} {...handlers()} />);

    expect(screen.getByRole("list", { name: /inputs/i })).toHaveTextContent("payload");
    expect(screen.getByRole("list", { name: /inputs/i })).toHaveTextContent("any");
    expect(screen.getByRole("list", { name: /outputs/i })).toHaveTextContent("payload");
  });

  it("deletes the selected node from a labelled button", async () => {
    const h = handlers();
    render(<ConfigPanel node={httpNode()} {...h} />);

    await userEvent.setup().click(screen.getByRole("button", { name: /delete node/i }));

    expect(h.onDelete).toHaveBeenCalledWith("http_1");
  });

  it("has no config fields for a manual trigger", () => {
    render(<ConfigPanel node={buildNode("trigger.manual", "t", { x: 0, y: 0 })} {...handlers()} />);

    expect(screen.getByText(/no settings/i)).toBeInTheDocument();
  });

  describe("the deprecated agent.llm node (ADR-019)", () => {
    const llm = () => buildNode("agent.llm", "llm_1", { x: 0, y: 0 });

    it("says it is deprecated and offers a one-click upgrade when Agents are available", async () => {
      const onUpgrade = vi.fn();
      render(<ConfigPanel node={llm()} {...handlers()} onUpgrade={onUpgrade} />);

      expect(screen.getByRole("note")).toHaveTextContent(/deprecated/i);
      await userEvent.setup().click(screen.getByRole("button", { name: /upgrade to agent/i }));

      expect(onUpgrade).toHaveBeenCalledWith("llm_1");
    });

    it("explains the deprecation without a button when upgrading is not possible", () => {
      render(<ConfigPanel node={llm()} {...handlers()} />);

      expect(screen.getByRole("note")).toHaveTextContent(/deprecated/i);
      expect(screen.queryByRole("button", { name: /upgrade/i })).not.toBeInTheDocument();
    });

    it("shows no deprecation note on other nodes", () => {
      render(<ConfigPanel node={httpNode()} {...handlers()} onUpgrade={vi.fn()} />);

      expect(screen.queryByRole("note")).not.toBeInTheDocument();
    });
  });

  it("edits tool arguments as JSON and rejects text that is not a JSON object", () => {
    const h = handlers();
    render(<ConfigPanel node={buildNode("action.tool", "tool_1", { x: 0, y: 0 })} {...h} />);
    const box = screen.getByRole("textbox", { name: /arguments/i });

    fireEvent.change(box, { target: { value: "not json" } });
    fireEvent.blur(box);
    expect(screen.getByRole("alert")).toHaveTextContent(/not valid json/i);
    expect(h.onConfigChange).not.toHaveBeenCalled();

    fireEvent.change(box, { target: { value: '{"query": "tech news", "max_results": 5}' } });
    fireEvent.blur(box);
    expect(h.onConfigChange).toHaveBeenCalledWith("tool_1", {
      arguments: { query: "tech news", max_results: 5 },
    });
  });
});
