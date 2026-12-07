"use client";

import { useEffect, useRef, useState, type KeyboardEvent } from "react";

import { listExecutions } from "@/features/executions/api";
import { cn } from "@/lib/utils";

export type EditorTab = "editor" | "executions" | "versions";

const TABS: { id: EditorTab; label: string }[] = [
  { id: "editor", label: "Editor" },
  { id: "executions", label: "Executions" },
  { id: "versions", label: "Versions" },
];

export const tabId = (tab: EditorTab) => `editor-tab-${tab}`;
export const panelId = (tab: EditorTab) => `editor-panel-${tab}`;

/** How many runs the workflow has, from the first page (more than a page reads "50+"). */
function useRunCount(organizationId: string, workflowId: string, refresh: unknown) {
  const [count, setCount] = useState<string | null>(null);
  useEffect(() => {
    const guard = { cancelled: false };
    listExecutions(organizationId, { workflowId, cursor: null }).then(
      (page) => {
        if (guard.cancelled) return;
        setCount(`${String(page.items.length)}${page.next_cursor === null ? "" : "+"}`);
      },
      () => undefined, // Without the count the tab still works.
    );
    return () => {
      guard.cancelled = true;
    };
  }, [organizationId, workflowId, refresh]);
  return count;
}

/** The "Editor | Executions | Versions" switch at the top of a workflow. */
export function EditorTabs({
  organizationId,
  workflowId,
  active,
  onChange,
}: {
  organizationId: string;
  workflowId: string;
  active: EditorTab;
  onChange: (tab: EditorTab) => void;
}) {
  // Counted again on every switch, so a run started meanwhile shows up.
  const count = useRunCount(organizationId, workflowId, active);
  const refs = useRef<Partial<Record<EditorTab, HTMLButtonElement | null>>>({});

  const onKeyDown = (event: KeyboardEvent<HTMLButtonElement>, index: number) => {
    if (event.key !== "ArrowLeft" && event.key !== "ArrowRight") return;
    event.preventDefault();
    const next = TABS[(index + (event.key === "ArrowRight" ? 1 : -1) + TABS.length) % TABS.length];
    if (next === undefined) return;
    onChange(next.id);
    refs.current[next.id]?.focus();
  };

  return (
    <div
      role="tablist"
      aria-label="Workflow views"
      className="flex items-center gap-1 border-b bg-background px-4"
    >
      {TABS.map((tab, index) => {
        const selected = tab.id === active;
        return (
          <button
            key={tab.id}
            ref={(el) => {
              refs.current[tab.id] = el;
            }}
            type="button"
            role="tab"
            id={tabId(tab.id)}
            aria-selected={selected}
            aria-controls={panelId(tab.id)}
            aria-label={
              tab.id === "executions" && count !== null ? `${tab.label} (${count} runs)` : tab.label
            }
            tabIndex={selected ? 0 : -1}
            onClick={() => {
              onChange(tab.id);
            }}
            onKeyDown={(event) => {
              onKeyDown(event, index);
            }}
            className={cn(
              "-mb-px inline-flex items-center gap-1.5 border-b-2 px-3 py-2 text-sm font-medium outline-none",
              "focus-visible:ring-2 focus-visible:ring-ring",
              selected
                ? "border-foreground text-foreground"
                : "border-transparent text-muted-foreground hover:text-foreground",
            )}
          >
            {tab.label}
            {tab.id === "executions" && count !== null && (
              <span className="rounded-full bg-muted px-1.5 py-0.5 text-xs text-muted-foreground">
                {count}
              </span>
            )}
          </button>
        );
      })}
    </div>
  );
}
