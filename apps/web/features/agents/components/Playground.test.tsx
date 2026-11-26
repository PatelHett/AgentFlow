import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import type { PlaygroundResult } from "../agentApi";
import { Playground } from "./Playground";

const completed: PlaygroundResult = {
  execution_id: "e1",
  status: "COMPLETED",
  output: { answer: "done" },
  error: null,
  error_type: null,
  tool_calls: [
    { tool: "data.lookup", outcome: "succeeded", executed: true },
    { tool: "mail.send", outcome: "denied", executed: false },
  ],
  would_have_called: [{ tool: "mail.send", arguments: { to: "a@b.c" } }],
};

describe("Playground", () => {
  it("runs the Draft with the typed input and shows what happened", async () => {
    const onRun = vi.fn().mockResolvedValue(completed);
    render(<Playground dirty={false} disabled={false} onRun={onRun} />);
    const user = userEvent.setup();

    await user.type(screen.getByLabelText("Test input"), "what is x?");
    await user.click(screen.getByRole("button", { name: "Run Draft" }));

    expect(onRun).toHaveBeenCalledWith("what is x?");
    expect(await screen.findByText("COMPLETED")).toBeInTheDocument();
    expect(screen.getByText(/"answer": "done"/)).toBeInTheDocument();
  });

  it("shows a Sensitive Tool as 'would have called', never as executed", async () => {
    render(<Playground dirty={false} disabled={false} onRun={() => Promise.resolve(completed)} />);
    const user = userEvent.setup();

    await user.type(screen.getByLabelText("Test input"), "go");
    await user.click(screen.getByRole("button", { name: "Run Draft" }));

    expect(await screen.findByText(/Would have called/)).toHaveTextContent(
      'Would have called mail.send with {"to":"a@b.c"}',
    );
    const calls = screen.getByRole("list", { name: "Tool calls" });
    expect(calls).toHaveTextContent("mail.send was not executed");
    expect(calls).toHaveTextContent("data.lookup ran");
  });

  it("will not run until the Draft is saved and there is an input", async () => {
    const onRun = vi.fn();
    render(<Playground dirty disabled={false} onRun={onRun} />);

    await userEvent.setup().type(screen.getByLabelText("Test input"), "x");

    expect(screen.getByRole("button", { name: "Run Draft" })).toBeDisabled();
    expect(screen.getByText(/Save the Draft/)).toBeInTheDocument();
  });

  it("shows an error when the run cannot be made", async () => {
    render(
      <Playground
        dirty={false}
        disabled={false}
        onRun={() => Promise.reject(new Error("the Playground is unavailable: no LLM provider"))}
      />,
    );
    const user = userEvent.setup();

    await user.type(screen.getByLabelText("Test input"), "x");
    await user.click(screen.getByRole("button", { name: "Run Draft" }));

    expect(await screen.findByRole("alert")).toHaveTextContent(/unavailable/);
  });
});
