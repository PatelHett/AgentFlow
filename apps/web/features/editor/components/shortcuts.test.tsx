import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { useEditorShortcuts, type ShortcutHandlers } from "./shortcuts";

function Harness(props: ShortcutHandlers) {
  useEditorShortcuts(props);
  return (
    <div>
      <input aria-label="url" />
      <textarea aria-label="expression" />
    </div>
  );
}

function setup() {
  const handlers: ShortcutHandlers = {
    onSave: vi.fn(),
    onUndo: vi.fn(),
    onRedo: vi.fn(),
    onDelete: vi.fn(),
    onAutoLayout: vi.fn(),
  };
  const { unmount } = render(<Harness {...handlers} />);
  return Object.assign(handlers, { unmount });
}

describe("keyboard shortcuts", () => {
  it("saves with Ctrl+S or Cmd+S and prevents the browser's save dialog", () => {
    const h = setup();

    const ctrl = fireEvent.keyDown(document.body, { key: "s", ctrlKey: true });
    fireEvent.keyDown(document.body, { key: "s", metaKey: true });

    expect(h.onSave).toHaveBeenCalledTimes(2);
    expect(ctrl).toBe(false); // preventDefault was called
  });

  it("undoes with Mod+Z and redoes with Mod+Shift+Z or Mod+Y", () => {
    const h = setup();

    fireEvent.keyDown(document.body, { key: "z", ctrlKey: true });
    fireEvent.keyDown(document.body, { key: "Z", ctrlKey: true, shiftKey: true });
    fireEvent.keyDown(document.body, { key: "y", metaKey: true });

    expect(h.onUndo).toHaveBeenCalledOnce();
    expect(h.onRedo).toHaveBeenCalledTimes(2);
  });

  it("deletes the selection with Delete or Backspace", () => {
    const h = setup();

    fireEvent.keyDown(document.body, { key: "Delete" });
    fireEvent.keyDown(document.body, { key: "Backspace" });

    expect(h.onDelete).toHaveBeenCalledTimes(2);
  });

  it("auto-lays out with Mod+Shift+L", () => {
    const h = setup();

    fireEvent.keyDown(document.body, { key: "L", ctrlKey: true, shiftKey: true });

    expect(h.onAutoLayout).toHaveBeenCalledOnce();
  });

  it("leaves text editing keys alone while typing in a field", () => {
    const h = setup();
    const field = screen.getByRole("textbox", { name: "url" });

    fireEvent.keyDown(field, { key: "Backspace" });
    fireEvent.keyDown(field, { key: "Delete" });
    fireEvent.keyDown(field, { key: "z", ctrlKey: true });
    fireEvent.keyDown(screen.getByRole("textbox", { name: "expression" }), { key: "Backspace" });

    expect(h.onDelete).not.toHaveBeenCalled();
    expect(h.onUndo).not.toHaveBeenCalled();
  });

  it("still saves from inside a field", () => {
    const h = setup();

    fireEvent.keyDown(screen.getByRole("textbox", { name: "url" }), { key: "s", ctrlKey: true });

    expect(h.onSave).toHaveBeenCalledOnce();
  });

  it("stops listening when the editor unmounts", () => {
    const h = setup();
    h.unmount();

    fireEvent.keyDown(document.body, { key: "s", ctrlKey: true });

    expect(h.onSave).not.toHaveBeenCalled();
  });
});
