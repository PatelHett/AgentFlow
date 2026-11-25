import { useEffect, useRef } from "react";

export interface ShortcutHandlers {
  onSave: () => void;
  onUndo: () => void;
  onRedo: () => void;
  onDelete: () => void;
  onAutoLayout: () => void;
}

function isTypingTarget(target: EventTarget | null): boolean {
  if (!(target instanceof HTMLElement)) return false;
  return (
    target.isContentEditable ||
    target.tagName === "INPUT" ||
    target.tagName === "TEXTAREA" ||
    target.tagName === "SELECT"
  );
}

/**
 * Editor shortcuts on the document. While typing in a field, text-editing keys (undo, delete)
 * keep their native meaning; only Save works everywhere.
 */
export function useEditorShortcuts(handlers: ShortcutHandlers): void {
  const latest = useRef(handlers);
  useEffect(() => {
    latest.current = handlers;
  });

  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      const h = latest.current;
      const mod = event.ctrlKey || event.metaKey;
      const key = event.key.toLowerCase();
      const typing = isTypingTarget(event.target);

      if (mod && key === "s") {
        event.preventDefault();
        h.onSave();
      } else if (typing) {
        return;
      } else if (mod && key === "z") {
        event.preventDefault();
        if (event.shiftKey) h.onRedo();
        else h.onUndo();
      } else if (mod && key === "y") {
        event.preventDefault();
        h.onRedo();
      } else if (mod && event.shiftKey && key === "l") {
        event.preventDefault();
        h.onAutoLayout();
      } else if (!mod && (event.key === "Delete" || event.key === "Backspace")) {
        h.onDelete();
      }
    };
    document.addEventListener("keydown", onKeyDown);
    return () => {
      document.removeEventListener("keydown", onKeyDown);
    };
  }, []);
}
