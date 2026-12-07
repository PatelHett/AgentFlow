import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { EditorScreen } from "./EditorScreen";

// Stable like Next's router: a new object per render would re-run the load effect.
const router = vi.hoisted(() => ({ replace: vi.fn(), push: vi.fn() }));
vi.mock("next/navigation", () => ({ useRouter: () => router }));
// React Flow needs real layout and measuring; the palette and toolbar are the interface under test.
vi.mock("./components/Canvas", () => ({ Canvas: () => <div data-testid="canvas-stub" /> }));
// The runs panel has its own tests; here only the switch between the two views matters.
vi.mock("./runs/WorkflowRuns", () => ({
  WorkflowRuns: ({ workflowId }: { workflowId: string }) => (
    <div data-testid="runs-stub">runs of {workflowId}</div>
  ),
}));

const json = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });

const savedVersion = json({
  id: "v1",
  workflow_id: "w1",
  version_number: 1,
  created_at: "",
  definition: {},
});

describe("saving while the canvas stays editable", () => {
  let finishSave: (response: Response) => void = () => undefined;

  beforeEach(() => {
    vi.stubGlobal(
      "fetch",
      vi.fn((url: string, init?: RequestInit) => {
        if (init?.method === "POST") {
          return new Promise<Response>((resolve) => {
            finishSave = resolve;
          });
        }
        if (url.endsWith("/versions/latest")) return Promise.resolve(json({}, 404));
        return Promise.resolve(
          json({ id: "w1", project_id: "p", name: "Flow", description: null }),
        );
      }),
    );
  });
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it("offers Delete workflow in the toolbar", async () => {
    render(<EditorScreen organizationId="o1" workflowId="w1" />);
    expect(await screen.findByRole("button", { name: "Delete workflow" })).toBeInTheDocument();
  });

  it("keeps an edit made during the save request unsaved", async () => {
    const user = userEvent.setup();
    render(<EditorScreen organizationId="o1" workflowId="w1" />);
    await user.click(await screen.findByRole("button", { name: /manual trigger/i }));
    await user.click(screen.getByRole("button", { name: "Save" }));

    // The POST is in flight; the user adds another node meanwhile.
    await user.click(screen.getByRole("button", { name: /http request/i }));
    finishSave(savedVersion.clone());

    await waitFor(() => {
      expect(screen.getByText("Version 1")).toBeInTheDocument();
    });
    expect(screen.getByText("Unsaved changes")).toBeInTheDocument();
    expect(screen.queryByText("All changes saved")).not.toBeInTheDocument();
  });

  it("shows all changes saved when nothing changed during the save", async () => {
    const user = userEvent.setup();
    render(<EditorScreen organizationId="o1" workflowId="w1" />);
    await user.click(await screen.findByRole("button", { name: /manual trigger/i }));
    await user.click(screen.getByRole("button", { name: "Save" }));
    finishSave(savedVersion.clone());

    expect(await screen.findByText("All changes saved")).toBeInTheDocument();
  });
});

describe("the Editor | Executions tabs", () => {
  beforeEach(() => {
    vi.stubGlobal(
      "fetch",
      vi.fn((url: string) => {
        if (url.endsWith("/versions/latest")) return Promise.resolve(json({}, 404));
        if (url.includes("/executions?")) {
          return Promise.resolve(json({ items: [], next_cursor: null }));
        }
        return Promise.resolve(
          json({ id: "w1", project_id: "p", name: "Flow", description: null }),
        );
      }),
    );
  });
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it("shows the runs in place of the canvas, keeping the toolbar and the unsaved edits", async () => {
    const user = userEvent.setup();
    render(<EditorScreen organizationId="o1" workflowId="w1" />);
    await user.click(await screen.findByRole("button", { name: /manual trigger/i }));
    expect(screen.getByRole("tab", { name: "Editor" })).toHaveAttribute("aria-selected", "true");

    await user.click(screen.getByRole("tab", { name: /Executions/ }));
    expect(screen.getByTestId("runs-stub")).toHaveTextContent("runs of w1");
    // The canvas stays mounted but hidden, so its viewport and the assistant chat survive.
    expect(screen.getByTestId("canvas-stub")).not.toBeVisible();
    expect(screen.queryByRole("button", { name: /http request/i })).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Save" })).toBeInTheDocument();

    await user.click(screen.getByRole("tab", { name: "Editor" }));
    expect(screen.getByTestId("canvas-stub")).toBeVisible();
    expect(screen.queryByTestId("runs-stub")).not.toBeInTheDocument();
    expect(screen.getByText("Unsaved changes")).toBeInTheDocument();
  });
});

describe("palette Presets from the tool catalogue", () => {
  const mailboxTool = {
    name: "mailbox.read",
    description: "Read the newest messages",
    enabled: true,
    requires_approval: false,
    idempotent: false,
    side_effects: "read",
    connection_kind: "mail",
    input_schema: { type: "object", properties: { limit: { type: "integer", default: 5 } } },
    output_schema: {
      type: "object",
      properties: { messages: { type: "array" }, count: { type: "integer" } },
    },
  };

  beforeEach(() => {
    vi.stubGlobal(
      "fetch",
      vi.fn((url: string) => {
        if (url.endsWith("/tools")) return Promise.resolve(json([mailboxTool]));
        if (url.endsWith("/versions/latest")) return Promise.resolve(json({}, 404));
        return Promise.resolve(
          json({ id: "w1", project_id: "p", name: "Flow", description: null }),
        );
      }),
    );
  });
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it("adds a preset as a plain tool node with its typed ports", async () => {
    const user = userEvent.setup();
    render(<EditorScreen organizationId="o1" workflowId="w1" />);

    await user.click(await screen.findByRole("button", { name: /mailbox reader/i }));

    expect(screen.getByRole("textbox", { name: /^label/i })).toHaveValue("Mailbox Reader");
    expect(screen.getByRole("list", { name: /outputs/i })).toHaveTextContent("messages");
    expect(screen.getByRole("list", { name: /outputs/i })).toHaveTextContent("count");
  });
});

describe("the Connection field offers my own connections (ADR-033)", () => {
  beforeEach(() => {
    vi.stubGlobal(
      "fetch",
      vi.fn((url: string) => {
        if (url.includes("/integrations?mine=true")) {
          return Promise.resolve(
            json([
              {
                id: "11111111-1111-4111-8111-111111111111",
                provider: "gmail",
                external_account_id: "alice@acme.com",
                status: "active",
                connected_by_id: "u1",
                mine: true,
                owner_email: null,
                last_checked_at: null,
                created_at: "2030-01-01T00:00:00Z",
              },
            ]),
          );
        }
        if (url.endsWith("/versions/latest")) return Promise.resolve(json({}, 404));
        return Promise.resolve(
          json({ id: "w1", project_id: "p", name: "Flow", description: null }),
        );
      }),
    );
  });
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it("shows the account e-mail, not an id, for a tool node", async () => {
    const user = userEvent.setup();
    render(<EditorScreen organizationId="o1" workflowId="w1" />);

    await user.click(await screen.findByRole("button", { name: /^tool/i }));

    expect(
      await screen.findByRole("option", { name: "alice@acme.com (gmail)" }),
    ).toBeInTheDocument();
  });
});

describe("AI field fill on the selected node (ADR-034)", () => {
  const suggested = {
    config: { tool: "mailbox.read", arguments: { limit: 5, unread_only: true } },
    explanation: "Reads the five newest unread messages.",
    warnings: [],
  };
  let fetchMock: ReturnType<typeof vi.fn>;

  beforeEach(() => {
    fetchMock = vi.fn((url: string) => {
      if (url.endsWith("/workflows/suggest-config")) return Promise.resolve(json(suggested));
      if (url.endsWith("/versions/latest")) return Promise.resolve(json({}, 404));
      return Promise.resolve(json({ id: "w1", project_id: "p", name: "Flow", description: null }));
    });
    vi.stubGlobal("fetch", fetchMock);
  });
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it("sends the canvas, applies the suggestion to the node and undoes it", async () => {
    const user = userEvent.setup();
    render(<EditorScreen organizationId="o1" workflowId="w1" />);
    await user.click(await screen.findByRole("button", { name: /^tool/i }));

    await user.type(
      screen.getByRole("textbox", { name: /describe what this node should do/i }),
      "read my 5 newest unread emails",
    );
    await user.click(screen.getByRole("button", { name: /suggest/i }));
    await user.click(await screen.findByRole("button", { name: /apply/i }));

    const call = fetchMock.mock.calls.find(([url]) =>
      String(url).endsWith("/workflows/suggest-config"),
    ) as [string, RequestInit];
    const body = JSON.parse(call[1].body as string) as {
      graph: { schema_version: string; nodes: { id: string }[] };
    };
    expect(body.graph.schema_version).toBe("1.0");
    expect(body.graph.nodes.map((n) => n.id)).toEqual(["tool_1"]);

    expect(screen.getByRole("textbox", { name: /^tool/i })).toHaveValue("mailbox.read");
    expect(screen.getByRole("textbox", { name: /arguments/i })).toHaveValue(
      JSON.stringify(suggested.config.arguments, null, 2),
    );
    expect(screen.getByText("Unsaved changes")).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "Undo" }));

    expect(screen.getByRole("textbox", { name: /^tool/i })).toHaveValue("");
    expect(screen.getByRole("textbox", { name: /arguments/i })).toHaveValue("{}");
  });
});

describe("the AI assistant chat builder (ADR-034)", () => {
  const proposal = {
    graph: {
      schema_version: "1.0",
      nodes: [
        {
          id: "start",
          type: "trigger.manual",
          category: "trigger",
          inputs: [],
          outputs: [],
          metadata: { label: "Start", description: null, position: { x: 0, y: 0 } },
          config: {},
        },
      ],
      edges: [],
    },
    explanations: [{ node_id: "start", explanation: "Starts the workflow." }],
    warnings: [],
    clarification_questions: [],
    validation: { valid: true, error_count: 0, warning_count: 0, issues: [] },
    reply: "Here is a starting point.",
  };
  const fetchMock = vi.fn<(url: string, init?: RequestInit) => Promise<Response>>((url) => {
    if (url.endsWith("/workflows/generate")) return Promise.resolve(json(proposal));
    if (url.endsWith("/versions/latest")) return Promise.resolve(json({}, 404));
    return Promise.resolve(json({ id: "w1", project_id: "p", name: "Flow", description: null }));
  });

  beforeEach(() => {
    fetchMock.mockClear();
    vi.stubGlobal("fetch", fetchMock);
  });
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it("opens with the assistant showing when asked to (Build with AI)", async () => {
    render(<EditorScreen organizationId="o1" workflowId="w1" openAssistant />);
    const toggle = await screen.findByRole("button", { name: "AI assistant" });
    expect(toggle).toHaveAttribute("aria-pressed", "true");
  });

  it("applies a proposal as an undoable, unsaved edit", async () => {
    const user = userEvent.setup();
    render(<EditorScreen organizationId="o1" workflowId="w1" />);

    const toggle = await screen.findByRole("button", { name: "AI assistant" });
    expect(toggle).toHaveAttribute("aria-pressed", "false");
    await user.click(toggle);
    expect(toggle).toHaveAttribute("aria-pressed", "true");
    const panel = screen.getByRole("region", { name: /ai assistant/i });

    await user.type(
      within(panel).getByRole("textbox", { name: /message/i }),
      "start by hand{Enter}",
    );
    await user.click(await within(panel).findByRole("button", { name: "Apply to canvas" }));

    expect(screen.getByText("Unsaved changes")).toBeInTheDocument();
    const posts = fetchMock.mock.calls.filter(([, init]) => init?.method === "POST");
    expect(posts.map(([url]) => url)).toEqual(["/api/backend/organizations/o1/workflows/generate"]);

    await user.click(screen.getByRole("button", { name: "Undo" }));
    expect(screen.getByText("All changes saved")).toBeInTheDocument();
  });

  it("sends the current canvas even when it does not validate yet", async () => {
    const user = userEvent.setup();
    render(<EditorScreen organizationId="o1" workflowId="w1" />);

    // A Tool node with no tool chosen is not a valid graph yet.
    await user.click(await screen.findByRole("button", { name: /^tool/i }));
    await user.click(screen.getByRole("button", { name: "AI assistant" }));
    const panel = screen.getByRole("region", { name: /ai assistant/i });
    await user.type(within(panel).getByRole("textbox", { name: /message/i }), "finish it{Enter}");
    await within(panel).findByText("Here is a starting point.");

    const call = fetchMock.mock.calls.find(([url]) => url.endsWith("/generate"));
    const body = JSON.parse(call?.[1]?.body as string) as {
      current_graph: { nodes: { type: string }[] };
    };
    expect(body.current_graph.nodes.map((n) => n.type)).toEqual(["action.tool"]);
  });
});

describe("validation results lead to the node with the problem", () => {
  beforeEach(() => {
    vi.stubGlobal(
      "fetch",
      vi.fn((url: string) => {
        if (url.endsWith("/validate")) {
          return Promise.resolve(
            json({
              valid: false,
              error_count: 1,
              warning_count: 0,
              issues: [
                {
                  code: "MISSING_REQUIRED_FIELD",
                  severity: "error",
                  node_id: "http_1",
                  message: "url is required",
                  suggested_resolution: "Enter the URL to call.",
                },
              ],
            }),
          );
        }
        if (url.endsWith("/versions/latest")) return Promise.resolve(json({}, 404));
        return Promise.resolve(
          json({ id: "w1", project_id: "p", name: "Flow", description: null }),
        );
      }),
    );
  });
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it("selects the node of an issue when the issue is clicked", async () => {
    const user = userEvent.setup();
    render(<EditorScreen organizationId="o1" workflowId="w1" />);
    await user.click(await screen.findByRole("button", { name: /http request/i }));
    await user.type(screen.getByRole("textbox", { name: /^url/i }), "https://example.com");
    await user.click(screen.getByRole("button", { name: /manual trigger/i }));
    expect(screen.getByRole("textbox", { name: /^label/i })).toHaveValue("Manual trigger");

    await user.click(screen.getByRole("button", { name: "Validate" }));
    await user.click(await screen.findByRole("button", { name: /show http request/i }));

    expect(screen.getByRole("textbox", { name: /^label/i })).toHaveValue("HTTP request");
  });

  it("can dismiss the results", async () => {
    const user = userEvent.setup();
    render(<EditorScreen organizationId="o1" workflowId="w1" />);
    await user.click(await screen.findByRole("button", { name: /http request/i }));
    await user.type(screen.getByRole("textbox", { name: /^url/i }), "https://example.com");
    await user.click(screen.getByRole("button", { name: "Validate" }));
    await user.click(await screen.findByRole("button", { name: /dismiss validation results/i }));

    expect(screen.queryByRole("region", { name: /validation results/i })).not.toBeInTheDocument();
  });
});

describe("a saved version the editor cannot open", () => {
  beforeEach(() => {
    vi.stubGlobal(
      "fetch",
      vi.fn((url: string, init?: RequestInit) => {
        if (init?.method === "DELETE") return Promise.resolve(new Response(null, { status: 204 }));
        if (url.endsWith("/versions/latest")) {
          return Promise.resolve(
            json({
              id: "v1",
              version_number: 1,
              created_at: "2030-01-01",
              definition: { name: "old" },
            }),
          );
        }
        return Promise.resolve(
          json({ id: "w1", project_id: "p", name: "Flow", description: null }),
        );
      }),
    );
  });
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it("explains it in plain words and offers a way back and a way out", async () => {
    render(<EditorScreen organizationId="o1" workflowId="w1" />);
    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent(/saved in an older format/i);
    expect(within(alert).getByRole("link", { name: /back to workflows/i })).toHaveAttribute(
      "href",
      "/workflows",
    );
    expect(within(alert).getByRole("button", { name: /start over/i })).toBeInTheDocument();
    // the validator's wording stays available for whoever needs it
    expect(within(alert).getByText(/technical details/i)).toBeInTheDocument();
  });

  it("can delete the workflow instead, after confirming", async () => {
    const user = userEvent.setup();
    render(<EditorScreen organizationId="o1" workflowId="w1" />);
    await user.click(await screen.findByRole("button", { name: "Delete workflow" }));
    const confirm = screen.getByRole("group", { name: /delete this workflow\?/i });
    await user.click(within(confirm).getByRole("button", { name: "Delete" }));

    await waitFor(() => {
      expect(router.push).toHaveBeenCalledWith("/workflows");
    });
    const deleteUrls = vi
      .mocked(fetch)
      .mock.calls.filter(([, init]) => init?.method === "DELETE")
      .map(([url]) => (typeof url === "string" ? url : ""));
    expect(deleteUrls).toEqual(["/api/backend/organizations/o1/workflows/w1"]);
  });

  it("start over opens an empty canvas; saving it becomes the next version", async () => {
    const user = userEvent.setup();
    render(<EditorScreen organizationId="o1" workflowId="w1" />);
    await user.click(await screen.findByRole("button", { name: /start over/i }));
    // the editor opens on top of the broken version: saving makes version 2
    expect(await screen.findByText("Version 1")).toBeInTheDocument();
    expect(screen.getByRole("searchbox", { name: /search nodes/i })).toBeInTheDocument();
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  });
});

const node = (id: string, type: string, config: Record<string, unknown>, label = id) => ({
  id,
  type,
  category: type.split(".")[0] === "trigger" ? "trigger" : "agent",
  inputs: [],
  outputs: [],
  metadata: { label, description: null, position: { x: 0, y: 0 } },
  config,
});

describe("the Versions tab (history, compare, restore)", () => {
  const v1 = {
    schema_version: "1.0",
    nodes: [node("start", "trigger.manual", {}, "Start")],
    edges: [],
  };
  const v2 = {
    schema_version: "1.0",
    nodes: [node("start", "trigger.manual", {}, "Begin")],
    edges: [],
  };
  const version = (n: number, definition: unknown) => ({
    id: `v${String(n)}`,
    workflow_id: "w1",
    version_number: n,
    created_at: "2026-12-07T10:00:00Z",
    created_by_id: "u1",
    created_by_name: "Ana",
    definition,
  });

  beforeEach(() => {
    vi.stubGlobal(
      "fetch",
      vi.fn((url: string) => {
        if (url.endsWith("/versions/latest")) return Promise.resolve(json(version(2, v2)));
        if (url.endsWith("/versions/1")) return Promise.resolve(json(version(1, v1)));
        if (url.endsWith("/versions/2")) return Promise.resolve(json(version(2, v2)));
        if (url.endsWith("/versions")) {
          return Promise.resolve(json([version(1, undefined), version(2, undefined)]));
        }
        if (url.includes("/executions?")) {
          return Promise.resolve(json({ items: [], next_cursor: null }));
        }
        return Promise.resolve(
          json({ id: "w1", project_id: "p", name: "Flow", description: null }),
        );
      }),
    );
  });
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it("restores an older version onto the canvas as an unsaved change that Undo reverts", async () => {
    const user = userEvent.setup();
    render(<EditorScreen organizationId="o1" workflowId="w1" />);
    await user.click(await screen.findByRole("tab", { name: "Versions" }));

    const current = await screen.findByRole("heading", { name: /Version 2/ });
    expect(current).toHaveTextContent("Current");
    await user.click(screen.getByRole("button", { name: "Restore version 1" }));

    expect(await screen.findByRole("tab", { name: "Editor" })).toHaveAttribute(
      "aria-selected",
      "true",
    );
    expect(screen.getByText("Unsaved changes")).toBeInTheDocument();
    expect(screen.getByTestId("notice")).toHaveTextContent("Version 1");

    await user.click(screen.getByRole("button", { name: "Undo" }));
    expect(screen.getByText("All changes saved")).toBeInTheDocument();
  });
});

describe("upgrading every deprecated LLM step at once", () => {
  const legacy = {
    schema_version: "1.0",
    nodes: [
      node("start", "trigger.manual", {}, "Start"),
      {
        ...node("summarize", "agent.llm", { prompt: "Summarize" }, "Summarize"),
        category: "agent",
      },
      {
        ...node("translate", "agent.llm", { prompt: "Translate" }, "Translate"),
        category: "agent",
      },
    ],
    edges: [],
  };

  beforeEach(() => {
    vi.stubGlobal(
      "fetch",
      vi.fn((url: string) => {
        if (url.endsWith("/versions/latest")) {
          return Promise.resolve(
            json({
              id: "v1",
              workflow_id: "w1",
              version_number: 1,
              created_at: "",
              definition: legacy,
            }),
          );
        }
        if (url.includes("/executions?")) {
          return Promise.resolve(json({ items: [], next_cursor: null }));
        }
        return Promise.resolve(
          json({ id: "w1", project_id: "p", name: "Flow", description: null }),
        );
      }),
    );
  });
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  const gateway = (fail: string | null = null) => ({
    ensureBuiltinAgent: vi.fn(),
    createAgentFromPrompt: vi.fn((prompt: string) =>
      prompt === fail ? Promise.reject(new Error("no")) : Promise.resolve(`av-${prompt}`),
    ),
  });

  it("offers Upgrade all and upgrades every step as one undoable edit", async () => {
    const user = userEvent.setup();
    const agents = gateway();
    render(<EditorScreen organizationId="o1" workflowId="w1" agents={agents} />);

    const banner = await screen.findByRole("status", { name: /old LLM agent type/ });
    expect(banner).toHaveTextContent("2 steps use the old LLM agent type");
    await user.click(within(banner).getByRole("button", { name: "Upgrade all" }));

    await waitFor(() => {
      expect(screen.queryByRole("status", { name: /old LLM agent type/ })).not.toBeInTheDocument();
    });
    expect(agents.createAgentFromPrompt).toHaveBeenCalledTimes(2);
    expect(screen.getByText("Unsaved changes")).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "Undo" }));
    expect(await screen.findByRole("status", { name: /old LLM agent type/ })).toHaveTextContent(
      "2 steps",
    );
  });

  it("reports the steps that could not be upgraded and upgrades the rest", async () => {
    const user = userEvent.setup();
    render(<EditorScreen organizationId="o1" workflowId="w1" agents={gateway("Translate")} />);

    const banner = await screen.findByRole("status", { name: /old LLM agent type/ });
    await user.click(within(banner).getByRole("button", { name: "Upgrade all" }));

    expect(await screen.findByRole("alert")).toHaveTextContent('"Translate" (translate)');
    expect(screen.getByRole("status", { name: /old LLM agent type/ })).toHaveTextContent(
      "1 step uses the old LLM agent type",
    );
  });

  it("is not offered without the Agents feature", async () => {
    render(<EditorScreen organizationId="o1" workflowId="w1" />);
    await screen.findByRole("tab", { name: "Editor" });
    expect(screen.queryByRole("status", { name: /old LLM agent type/ })).not.toBeInTheDocument();
  });
});
