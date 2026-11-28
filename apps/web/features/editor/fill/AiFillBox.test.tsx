import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi, type Mock } from "vitest";

import { ConfigPanel, type ConfigPanelProps } from "../components/ConfigPanel";
import { buildNode, type WorkflowNode } from "../model/catalog";

const json = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });

const toolNode = (): WorkflowNode => {
  const node = buildNode("action.tool", "mail_1", { x: 0, y: 0 });
  return { ...node, config: { tool: "mailbox.search", arguments: {} } } as WorkflowNode;
};

const graph = {
  schema_version: "1.0",
  nodes: [{ id: "mail_1" }],
  edges: [],
};

const suggestion = {
  config: { tool: "mailbox.read", arguments: { limit: 5, unread_only: true } },
  explanation: "Reads the five newest unread messages.",
  warnings: ["Select a connection."],
};

function renderPanel(overrides: Partial<ConfigPanelProps> = {}) {
  const props: ConfigPanelProps = {
    node: toolNode(),
    onConfigChange: vi.fn(),
    onRename: vi.fn(),
    onDelete: vi.fn(),
    aiFill: { organizationId: "o1", graph: () => graph },
    ...overrides,
  };
  const view = render(<ConfigPanel {...props} />);
  return { props, view };
}

async function suggest(text = "read my 5 newest unread emails") {
  const user = userEvent.setup();
  await user.type(
    screen.getByRole("textbox", { name: /describe what this node should do/i }),
    text,
  );
  await user.click(screen.getByRole("button", { name: /suggest/i }));
  return user;
}

describe("AI field fill", () => {
  let fetchMock: Mock<(url: string, init?: RequestInit) => Promise<Response>>;

  beforeEach(() => {
    fetchMock = vi.fn(() => Promise.resolve(json(suggestion)));
    vi.stubGlobal("fetch", fetchMock);
  });
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it("offers a prompt box with a placeholder tailored to the node type", () => {
    renderPanel();

    expect(
      screen.getByRole("textbox", { name: /describe what this node should do/i }),
    ).toHaveAttribute("placeholder", expect.stringMatching(/unread emails/i));
  });

  it("posts the node, the instruction, its current config and the whole canvas", async () => {
    renderPanel();
    await suggest();

    await waitFor(() => {
      expect(fetchMock).toHaveBeenCalled();
    });
    const [url, init] = fetchMock.mock.calls[0] as [string, RequestInit];
    expect(url).toBe("/api/backend/organizations/o1/workflows/suggest-config");
    expect(init.method).toBe("POST");
    expect(JSON.parse(init.body as string)).toEqual({
      node_type: "action.tool",
      node_id: "mail_1",
      instruction: "read my 5 newest unread emails",
      current_config: { tool: "mailbox.search", arguments: {} },
      graph,
    });
  });

  it("disables Suggest and says it is thinking while the request runs", async () => {
    fetchMock.mockImplementation(() => new Promise<Response>(() => undefined));
    renderPanel();
    await suggest();

    expect(await screen.findByRole("button", { name: /thinking/i })).toBeDisabled();
  });

  it("does not send an empty instruction", () => {
    renderPanel();

    expect(screen.getByRole("button", { name: /suggest/i })).toBeDisabled();
  });

  it("previews the suggestion field by field with the explanation and warnings", async () => {
    renderPanel();
    await suggest();

    const preview = await screen.findByRole("region", { name: /suggested settings/i });
    expect(preview).toHaveTextContent("Tool");
    expect(preview).toHaveTextContent("mailbox.search");
    expect(preview).toHaveTextContent("mailbox.read");
    expect(preview).toHaveTextContent("Arguments (JSON)");
    // JSON fields are pretty-printed.
    const blocks = [...preview.querySelectorAll("pre")].map((pre) => pre.textContent);
    expect(blocks).toContain(JSON.stringify(suggestion.config.arguments, null, 2));
    expect(preview).toHaveTextContent("Reads the five newest unread messages.");
    expect(preview).toHaveTextContent("Select a connection.");
  });

  it("applies the suggested config through the normal config change path", async () => {
    const { props } = renderPanel();
    const user = await suggest();

    await user.click(await screen.findByRole("button", { name: /apply/i }));

    expect(props.onConfigChange).toHaveBeenCalledWith("mail_1", suggestion.config);
    expect(screen.queryByRole("region", { name: /suggested settings/i })).not.toBeInTheDocument();
  });

  it("discards the suggestion without touching the node", async () => {
    const { props } = renderPanel();
    const user = await suggest();

    await user.click(await screen.findByRole("button", { name: /discard/i }));

    expect(props.onConfigChange).not.toHaveBeenCalled();
    expect(screen.queryByRole("region", { name: /suggested settings/i })).not.toBeInTheDocument();
  });

  it("clears a pending suggestion when another node is selected", async () => {
    const { props, view } = renderPanel();
    await suggest();
    await screen.findByRole("region", { name: /suggested settings/i });

    const other = buildNode("trigger.schedule", "sched_1", { x: 0, y: 0 });
    view.rerender(<ConfigPanel {...props} node={other} />);

    expect(screen.queryByRole("region", { name: /suggested settings/i })).not.toBeInTheDocument();
    expect(
      screen.getByRole("textbox", { name: /describe what this node should do/i }),
    ).toHaveAttribute("placeholder", expect.stringMatching(/weekday/i));
  });

  it.each([
    [422, { detail: "The model suggested an unknown tool." }, /unknown tool/i],
    [403, { detail: "forbidden" }, /viewers cannot edit/i],
    [429, { detail: "slow down" }, /rate limit/i],
    [500, {}, /try again/i],
  ])("explains a %i answer", async (status, body, message) => {
    fetchMock.mockImplementation(() => Promise.resolve(json(body, status)));
    renderPanel();
    await suggest();

    expect(await screen.findByRole("alert")).toHaveTextContent(message);
  });

  it("points to the LLM provider settings when none is configured", async () => {
    fetchMock.mockImplementation(() =>
      Promise.resolve(json({ code: "PROVIDER_NOT_CONFIGURED", detail: "x" }, 503)),
    );
    renderPanel();
    await suggest();

    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent(/add an llm provider in settings: llm providers/i);
    expect(screen.getByRole("link", { name: /llm providers/i })).toHaveAttribute("href");
  });

  it("is hidden for nodes without settings", () => {
    renderPanel({ node: buildNode("trigger.manual", "t", { x: 0, y: 0 }) });

    expect(
      screen.queryByRole("textbox", { name: /describe what this node should do/i }),
    ).not.toBeInTheDocument();
  });

  it("is hidden when the editor is read-only", () => {
    renderPanel({ aiFill: { organizationId: "o1", graph: () => graph, readOnly: true } });

    expect(
      screen.queryByRole("textbox", { name: /describe what this node should do/i }),
    ).not.toBeInTheDocument();
  });
});
