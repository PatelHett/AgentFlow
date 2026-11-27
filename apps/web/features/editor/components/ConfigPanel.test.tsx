import { fireEvent, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import type { Connection } from "@/features/connections/api";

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

  describe("the Connection field of a tool node (ADR-033)", () => {
    const toolNode = () => buildNode("action.tool", "tool_1", { x: 0, y: 0 });
    const mine = (over: Partial<Connection> = {}): Connection => ({
      id: "11111111-1111-4111-8111-111111111111",
      provider: "gmail",
      external_account_id: "alice@acme.com",
      status: "active",
      connected_by_id: "u1",
      mine: true,
      owner_email: null,
      last_checked_at: null,
      created_at: "2030-01-01T00:00:00Z",
      ...over,
    });

    it("stays a plain text box until the list of my connections is known", () => {
      render(<ConfigPanel node={toolNode()} {...handlers()} />);

      expect(screen.getByRole("textbox", { name: /connection/i })).toBeInTheDocument();
    });

    it("becomes a dropdown of my usable connections with the account, not the id", async () => {
      const h = handlers();
      const connections = [
        mine(),
        mine({
          id: "22222222-2222-4222-8222-222222222222",
          external_account_id: "old@acme.com",
          status: "expired",
        }),
        mine({
          id: "33333333-3333-4333-8333-333333333333",
          external_account_id: "bob@acme.com",
          mine: false,
        }),
      ];
      render(<ConfigPanel node={toolNode()} {...h} connections={connections} />);

      const select = screen.getByRole("combobox", { name: /connection/i });
      expect(screen.getByRole("option", { name: "alice@acme.com (gmail)" })).toBeInTheDocument();
      expect(screen.queryByRole("option", { name: /old@acme.com/ })).not.toBeInTheDocument();
      expect(screen.queryByRole("option", { name: /bob@acme.com/ })).not.toBeInTheDocument();
      expect(screen.queryByText(/1111/)).not.toBeInTheDocument();

      await userEvent.selectOptions(select, "alice@acme.com (gmail)");

      expect(h.onConfigChange).toHaveBeenCalledWith("tool_1", {
        connection_id: "11111111-1111-4111-8111-111111111111",
      });
    });

    it("keeps a saved id that is no longer usable visible instead of dropping it", () => {
      const node = toolNode();
      (node.config as Record<string, unknown>)["connection_id"] =
        "99999999-9999-4999-8999-999999999999";
      render(<ConfigPanel node={node} {...handlers()} connections={[mine()]} />);

      expect(screen.getByRole("combobox", { name: /connection/i })).toHaveValue(
        "99999999-9999-4999-8999-999999999999",
      );
      expect(screen.getByRole("option", { name: /Unavailable connection/ })).toBeInTheDocument();
    });

    it("points to Connect Gmail when I have no connection", () => {
      render(<ConfigPanel node={toolNode()} {...handlers()} connections={[]} />);

      expect(screen.getByRole("link", { name: "Connect Gmail" })).toHaveAttribute(
        "href",
        "/settings/connections",
      );
    });
  });
});
