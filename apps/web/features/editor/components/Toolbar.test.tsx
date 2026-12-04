import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import { Toolbar, type ToolbarProps } from "./Toolbar";

function setup(overrides: Partial<ToolbarProps> = {}) {
  const props: ToolbarProps = {
    title: "Email Assistant",
    version: 3,
    dirty: false,
    busy: false,
    canUndo: false,
    canRedo: false,
    onSave: vi.fn(),
    onValidate: vi.fn(),
    onPublish: vi.fn(),
    onUndo: vi.fn(),
    onRedo: vi.fn(),
    onAutoLayout: vi.fn(),
    onTest: vi.fn(),
    ...overrides,
  };
  render(<Toolbar {...props} />);
  return props;
}

describe("Toolbar", () => {
  it("shows the workflow title and version", () => {
    setup();

    expect(screen.getByRole("heading", { name: "Email Assistant" })).toBeInTheDocument();
    expect(screen.getByText("Version 3")).toBeInTheDocument();
  });

  it("links back to the workflow list", () => {
    setup();

    expect(screen.getByRole("link", { name: /back to workflows/i })).toHaveAttribute(
      "href",
      "/workflows",
    );
  });

  it("explains in a tooltip why a disabled action cannot run", async () => {
    setup({ dirty: false });

    await userEvent.setup().hover(screen.getByRole("button", { name: "Save" }));

    expect(await screen.findByRole("tooltip")).toHaveTextContent(/no unsaved changes/i);
  });

  it("shows the keyboard shortcut in the tooltip", async () => {
    setup({ canUndo: true });

    await userEvent.setup().hover(screen.getByRole("button", { name: "Undo" }));

    expect(await screen.findByRole("tooltip")).toHaveTextContent(/z/i);
    expect(screen.getByRole("button", { name: "Undo" })).toHaveAttribute(
      "aria-keyshortcuts",
      "Control+Z",
    );
  });

  it("labels a workflow that has never been saved as a draft", () => {
    setup({ version: null });

    expect(screen.getByText(/draft/i)).toBeInTheDocument();
  });

  it("is a labelled toolbar whose actions have accessible names", () => {
    setup();

    expect(screen.getByRole("toolbar", { name: /workflow actions/i })).toBeInTheDocument();
    for (const name of ["Save", "Validate", "Test run", "Publish", "Undo", "Redo", "Tidy up"]) {
      expect(screen.getByRole("button", { name })).toBeInTheDocument();
    }
  });

  it("indicates unsaved changes with a status message and enables Save", async () => {
    const props = setup({ dirty: true });

    expect(screen.getByRole("status")).toHaveTextContent(/unsaved changes/i);
    await userEvent.setup().click(screen.getByRole("button", { name: "Save" }));
    expect(props.onSave).toHaveBeenCalledOnce();
  });

  it("shows that everything is saved and disables Save when nothing changed", async () => {
    const props = setup({ dirty: false });

    expect(screen.getByRole("status")).toHaveTextContent(/all changes saved/i);
    const save = screen.getByRole("button", { name: "Save" });
    expect(save).toHaveAttribute("aria-disabled", "true");
    await userEvent.setup().click(save);
    expect(props.onSave).not.toHaveBeenCalled();
  });

  it("runs Test on a saved workflow", async () => {
    const props = setup();

    await userEvent.setup().click(screen.getByRole("button", { name: "Test run" }));
    expect(props.onTest).toHaveBeenCalledOnce();
  });

  it("keeps Test disabled while there are unsaved changes and says why", async () => {
    const props = setup({ dirty: true });

    const test = screen.getByRole("button", { name: "Test run" });
    expect(test).toHaveAttribute("aria-disabled", "true");
    expect(test).toHaveAccessibleDescription(/save the workflow first/i);
    await userEvent.setup().click(test);
    expect(props.onTest).not.toHaveBeenCalled();
  });

  it("disables undo and redo until there is history", async () => {
    const props = setup({ canUndo: true, canRedo: false });
    const user = userEvent.setup();

    await user.click(screen.getByRole("button", { name: "Undo" }));
    await user.click(screen.getByRole("button", { name: "Redo" }));

    expect(props.onUndo).toHaveBeenCalledOnce();
    expect(props.onRedo).not.toHaveBeenCalled();
  });

  it("runs validate, publish and auto-layout", async () => {
    const props = setup();
    const user = userEvent.setup();

    await user.click(screen.getByRole("button", { name: "Validate" }));
    await user.click(screen.getByRole("button", { name: "Publish" }));
    await user.click(screen.getByRole("button", { name: "Tidy up" }));

    expect(props.onValidate).toHaveBeenCalledOnce();
    expect(props.onPublish).toHaveBeenCalledOnce();
    expect(props.onAutoLayout).toHaveBeenCalledOnce();
  });

  it("disables server actions while a request is in flight", async () => {
    const props = setup({ dirty: true, busy: true });

    await userEvent.setup().click(screen.getByRole("button", { name: "Save" }));

    expect(props.onSave).not.toHaveBeenCalled();
  });
});

describe("Toolbar AI assistant toggle", () => {
  it("toggles the assistant panel and reports whether it is open", async () => {
    const onToggleAssistant = vi.fn();
    setup({ assistantOpen: true, onToggleAssistant });

    const toggle = screen.getByRole("button", { name: "AI assistant" });
    expect(toggle).toHaveAttribute("aria-pressed", "true");
    await userEvent.setup().click(toggle);
    expect(onToggleAssistant).toHaveBeenCalledOnce();
  });

  it("has no assistant toggle when the editor does not offer one", () => {
    setup();

    expect(screen.queryByRole("button", { name: "AI assistant" })).not.toBeInTheDocument();
  });
});
