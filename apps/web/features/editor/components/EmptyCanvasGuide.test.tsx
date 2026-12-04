import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import { EmptyCanvasGuide } from "./EmptyCanvasGuide";

describe("EmptyCanvasGuide", () => {
  it("invites the person to add a trigger first", () => {
    render(<EmptyCanvasGuide onAddTrigger={vi.fn()} />);

    expect(screen.getByRole("heading", { name: /add a trigger to start/i })).toBeInTheDocument();
  });

  it("adds the chosen trigger", async () => {
    const onAddTrigger = vi.fn();
    const user = userEvent.setup();
    render(<EmptyCanvasGuide onAddTrigger={onAddTrigger} />);

    await user.click(screen.getByRole("button", { name: /start manually/i }));
    await user.click(screen.getByRole("button", { name: /start on a schedule/i }));
    await user.click(screen.getByRole("button", { name: /start from a webhook/i }));

    expect(onAddTrigger.mock.calls).toEqual([
      ["trigger.manual"],
      ["trigger.schedule"],
      ["trigger.webhook"],
    ]);
  });

  it("offers the AI assistant when the editor has one", async () => {
    const onOpenAssistant = vi.fn();
    render(<EmptyCanvasGuide onAddTrigger={vi.fn()} onOpenAssistant={onOpenAssistant} />);

    await userEvent.setup().click(screen.getByRole("button", { name: /describe it to the ai/i }));

    expect(onOpenAssistant).toHaveBeenCalledOnce();
  });

  it("has no assistant button without an assistant", () => {
    render(<EmptyCanvasGuide onAddTrigger={vi.fn()} />);

    expect(screen.queryByRole("button", { name: /ai/i })).not.toBeInTheDocument();
  });
});
