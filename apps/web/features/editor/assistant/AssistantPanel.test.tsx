import type { WorkflowGraph } from "@agentflow/workflow-schema";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import { buildNode } from "../model/catalog";

import { AssistantPanel, type AssistantPanelProps } from "./AssistantPanel";

const json = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });

const proposalGraph: WorkflowGraph = {
  schema_version: "1.0",
  nodes: [
    buildNode("trigger.manual", "start", { x: 0, y: 0 }),
    buildNode("action.tool", "mail_1", { x: 300, y: 0 }),
  ],
  edges: [{ id: "e1", source: "start", target: "mail_1", source_handle: null }],
};

const proposal = (overrides: Record<string, unknown> = {}) => ({
  graph: proposalGraph,
  explanations: [
    { node_id: "start", explanation: "Starts the workflow by hand." },
    { node_id: "mail_1", explanation: "Reads the five newest unread e-mails." },
  ],
  warnings: [{ kind: "assumption", message: "Select a connection for mail_1." }],
  clarification_questions: [],
  validation: { valid: true, error_count: 0, warning_count: 0, issues: [] },
  reply: "Here is a workflow that reads your mail.",
  ...overrides,
});

function setup(
  responses: (() => Promise<Response>)[],
  overrides: Partial<AssistantPanelProps> = {},
) {
  const queue = [...responses];
  const fetchMock = vi.fn<(url: string, init?: RequestInit) => Promise<Response>>(() => {
    const next = queue.shift();
    return next ? next() : Promise.resolve(json({}, 500));
  });
  vi.stubGlobal("fetch", fetchMock);
  const props: AssistantPanelProps = {
    organizationId: "org1",
    currentGraph: null,
    dirty: false,
    onApply: vi.fn(),
    onClose: vi.fn(),
    ...overrides,
  };
  render(<AssistantPanel {...props} />);
  const bodies = () =>
    fetchMock.mock.calls.map(([, init]) => JSON.parse(init?.body as string) as unknown);
  return { props, fetchMock, bodies, user: userEvent.setup() };
}

const input = () => screen.getByRole("textbox", { name: /message/i });

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("AssistantPanel", () => {
  it("is a labelled region with a polite transcript", () => {
    setup([]);

    expect(screen.getByRole("region", { name: /ai assistant/i })).toBeInTheDocument();
    expect(screen.getByRole("log", { name: /conversation/i })).toHaveAttribute(
      "aria-live",
      "polite",
    );
    expect(screen.getByRole("button", { name: /close ai assistant/i })).toBeInTheDocument();
  });

  it("sends the message, the current graph and no history on the first turn", async () => {
    const current: WorkflowGraph = {
      schema_version: "1.0",
      nodes: [buildNode("action.http", "http_1", { x: 0, y: 0 })],
      edges: [],
    };
    const { user, fetchMock, bodies } = setup([() => Promise.resolve(json(proposal()))], {
      currentGraph: current,
    });

    await user.type(input(), "read my 5 unread emails");
    await user.click(screen.getByRole("button", { name: "Send" }));

    await screen.findByText("Here is a workflow that reads your mail.");
    expect(fetchMock.mock.calls[0]?.[0]).toBe("/api/backend/organizations/org1/workflows/generate");
    expect(bodies()[0]).toEqual({
      description: "read my 5 unread emails",
      history: [],
      current_graph: current,
    });
  });

  it("sends earlier turns as history, oldest first", async () => {
    const { user, bodies } = setup([
      () => Promise.resolve(json(proposal())),
      () => Promise.resolve(json(proposal({ reply: "Added an approval step." }))),
    ]);

    await user.type(input(), "read my mail{Enter}");
    await screen.findByText("Here is a workflow that reads your mail.");
    await user.type(input(), "also add an approval step{Enter}");
    await screen.findByText("Added an approval step.");

    expect(bodies()[1]).toEqual({
      description: "also add an approval step",
      history: [
        { role: "user", content: "read my mail" },
        { role: "assistant", content: "Here is a workflow that reads your mail." },
      ],
      current_graph: null,
    });
  });

  it("sends with Enter and inserts a newline with Shift+Enter", async () => {
    const { user, fetchMock } = setup([() => Promise.resolve(json(proposal()))]);

    await user.type(input(), "line one{Shift>}{Enter}{/Shift}line two");
    expect(fetchMock).not.toHaveBeenCalled();
    expect(input()).toHaveValue("line one\nline two");

    await user.keyboard("{Enter}");
    await screen.findByText("Here is a workflow that reads your mail.");
    expect(fetchMock).toHaveBeenCalledOnce();
    expect(input()).toHaveValue("");
  });

  it("disables the input and shows progress while waiting", async () => {
    let finish: (response: Response) => void = () => undefined;
    const { user } = setup([
      () =>
        new Promise<Response>((resolve) => {
          finish = resolve;
        }),
    ]);

    await user.type(input(), "read my mail{Enter}");

    expect(input()).toBeDisabled();
    expect(screen.getByRole("button", { name: "Send" })).toBeDisabled();
    expect(screen.getByRole("status")).toHaveTextContent(/thinking/i);

    finish(json(proposal()));
    await screen.findByText("Here is a workflow that reads your mail.");
    expect(input()).toBeEnabled();
  });

  it("shows the proposal: explanations, warnings and the validation summary", async () => {
    const { user } = setup([
      () =>
        Promise.resolve(
          json(
            proposal({
              validation: {
                valid: false,
                error_count: 1,
                warning_count: 0,
                issues: [
                  {
                    code: "missing_config",
                    severity: "error",
                    message: "Tool node mail_1 has no connection.",
                    node_id: "mail_1",
                    suggested_resolution: "Select a connection.",
                  },
                ],
              },
            }),
          ),
        ),
    ]);

    await user.type(input(), "read my mail{Enter}");

    const card = await screen.findByRole("article", { name: /proposed workflow/i });
    expect(within(card).getByText("Reads the five newest unread e-mails.")).toBeInTheDocument();
    expect(within(card).getByText("Select a connection for mail_1.")).toBeInTheDocument();
    expect(within(card).getByText(/1 error/i)).toBeInTheDocument();
    expect(within(card).getByText(/tool node mail_1 has no connection/i)).toBeInTheDocument();
  });

  it("shows a valid proposal as valid", async () => {
    const { user } = setup([() => Promise.resolve(json(proposal()))]);

    await user.type(input(), "read my mail{Enter}");

    const card = await screen.findByRole("article", { name: /proposed workflow/i });
    expect(within(card).getByText(/^valid$/i)).toBeInTheDocument();
  });

  it("shows clarification questions as the assistant's questions and sends the answer", async () => {
    const { user, bodies } = setup([
      () =>
        Promise.resolve(
          json(
            proposal({
              reply: "I have a couple of questions.",
              clarification_questions: ["Which mailbox should I read?", "How often?"],
            }),
          ),
        ),
      () => Promise.resolve(json(proposal({ reply: "Done." }))),
    ]);

    await user.type(input(), "read my mail{Enter}");

    const questions = await screen.findByRole("list", { name: /questions from the assistant/i });
    expect(within(questions).getByText("Which mailbox should I read?")).toBeInTheDocument();
    expect(within(questions).getByText("How often?")).toBeInTheDocument();

    await user.type(input(), "the work inbox, hourly{Enter}");
    await screen.findByText("Done.");
    const sent = bodies()[1] as { history: { role: string; content: string }[] };
    expect(sent.history[1]?.content).toContain("Which mailbox should I read?");
  });

  it("applies a proposal straight away when the canvas has no unsaved changes", async () => {
    const { user, props } = setup([() => Promise.resolve(json(proposal()))]);

    await user.type(input(), "read my mail{Enter}");
    await user.click(await screen.findByRole("button", { name: "Apply to canvas" }));

    expect(props.onApply).toHaveBeenCalledWith(proposalGraph);
  });

  it("asks before replacing a canvas with unsaved changes", async () => {
    const { user, props } = setup([() => Promise.resolve(json(proposal()))], { dirty: true });

    await user.type(input(), "read my mail{Enter}");
    await user.click(await screen.findByRole("button", { name: "Apply to canvas" }));

    expect(props.onApply).not.toHaveBeenCalled();
    expect(screen.getByText(/unsaved changes/i)).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Cancel" }));
    expect(props.onApply).not.toHaveBeenCalled();

    await user.click(screen.getByRole("button", { name: "Apply to canvas" }));
    await user.click(screen.getByRole("button", { name: "Replace canvas" }));
    expect(props.onApply).toHaveBeenCalledWith(proposalGraph);
  });

  it("links to the LLM provider settings when no provider is configured", async () => {
    const { user } = setup([
      () =>
        Promise.resolve(
          json({ error: { code: "PROVIDER_NOT_CONFIGURED", message: "No provider" } }, 503),
        ),
    ]);

    await user.type(input(), "read my mail{Enter}");

    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent(/add an llm provider in settings: llm providers/i);
    expect(within(alert).getByRole("link", { name: /llm providers/i })).toHaveAttribute(
      "href",
      "/settings/llm-providers",
    );
    // The message comes back to the box so the person can send it again.
    expect(input()).toHaveValue("read my mail");
  });

  it.each([
    [403, /viewer/i],
    [429, /too many requests/i],
    [500, /try again/i],
  ])("explains a %i response", async (status, message) => {
    const { user } = setup([() => Promise.resolve(json({}, status))]);

    await user.type(input(), "read my mail{Enter}");

    expect(await screen.findByRole("alert")).toHaveTextContent(message);
  });

  it("does not send an empty message", async () => {
    const { user, fetchMock } = setup([]);

    await user.type(input(), "   {Enter}");
    await user.click(screen.getByRole("button", { name: "Send" }));

    await waitFor(() => {
      expect(fetchMock).not.toHaveBeenCalled();
    });
  });
});
