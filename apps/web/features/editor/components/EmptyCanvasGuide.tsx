import { Sparkles } from "lucide-react";

import type { NodeType } from "../model/catalog";
import { NodeIcon } from "./nodeVisuals";

const TRIGGERS: { type: NodeType; label: string; hint: string }[] = [
  { type: "trigger.manual", label: "Start manually", hint: "Run it yourself with a click" },
  { type: "trigger.schedule", label: "Start on a schedule", hint: "Every day, hour or week" },
  { type: "trigger.webhook", label: "Start from a webhook", hint: "When another app calls in" },
];

/** Shown on an empty canvas: every workflow starts with a trigger. */
export function EmptyCanvasGuide({
  onAddTrigger,
  onOpenAssistant,
}: {
  onAddTrigger: (type: NodeType) => void;
  onOpenAssistant?: () => void;
}) {
  return (
    <div className="pointer-events-none absolute inset-0 z-10 flex items-center justify-center p-6">
      <section
        aria-labelledby="empty-canvas-title"
        className="pointer-events-auto w-full max-w-md rounded-2xl border bg-card/95 p-6 text-center shadow-lg backdrop-blur"
      >
        <h2 id="empty-canvas-title" className="text-lg font-semibold">
          Add a trigger to start
        </h2>
        <p className="mt-1 text-sm text-muted-foreground">
          A trigger decides when your workflow runs. Then add steps from the panel on the left.
        </p>
        <div className="mt-4 flex flex-col gap-2">
          {TRIGGERS.map((trigger) => (
            <button
              key={trigger.type}
              type="button"
              onClick={() => {
                onAddTrigger(trigger.type);
              }}
              className="flex items-center gap-3 rounded-lg border bg-background px-3 py-2 text-left transition-colors hover:border-ring hover:bg-accent focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
            >
              <NodeIcon type={trigger.type} size="sm" />
              <span>
                <span className="block text-sm font-medium">{trigger.label}</span>
                <span className="block text-xs text-muted-foreground">{trigger.hint}</span>
              </span>
            </button>
          ))}
        </div>
        {onOpenAssistant && (
          <>
            <p className="mt-4 text-xs text-muted-foreground">or let AI draft it for you</p>
            <button
              type="button"
              onClick={onOpenAssistant}
              className="mt-2 inline-flex items-center gap-2 rounded-md border border-violet-300 bg-violet-50 px-3 py-1.5 text-sm font-medium text-violet-800 transition-colors hover:bg-violet-100 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring dark:border-violet-800 dark:bg-violet-950 dark:text-violet-200"
            >
              <Sparkles aria-hidden className="size-4" />
              Describe it to the AI assistant
            </button>
          </>
        )}
      </section>
    </div>
  );
}
