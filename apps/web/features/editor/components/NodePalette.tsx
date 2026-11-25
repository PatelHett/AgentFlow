import type { DragEvent } from "react";

import { NODE_SPECS, PALETTE_GROUPS, type NodeType } from "../model/catalog";

export const DRAG_MIME = "application/x-agentflow-node";

export interface NodePaletteProps {
  onAdd: (type: NodeType) => void;
}

export function NodePalette({ onAdd }: NodePaletteProps) {
  const onDragStart = (event: DragEvent<HTMLButtonElement>, type: NodeType) => {
    event.dataTransfer.setData(DRAG_MIME, type);
    event.dataTransfer.effectAllowed = "copy";
  };

  return (
    <nav
      aria-label="Node palette"
      className="flex w-60 shrink-0 flex-col gap-4 overflow-y-auto border-r bg-card p-3"
    >
      <p className="text-xs text-muted-foreground">
        Drag a node onto the canvas, or press Enter on it to add it.
      </p>
      {PALETTE_GROUPS.map((group) => (
        <div key={group.id} role="group" aria-label={group.label} className="flex flex-col gap-1.5">
          <h2 className="text-xs font-semibold uppercase tracking-wide text-muted-foreground">
            {group.label}
          </h2>
          {NODE_SPECS.filter((spec) => spec.group === group.id).map((spec) => (
            <button
              key={spec.type}
              type="button"
              draggable
              onDragStart={(event) => {
                onDragStart(event, spec.type);
              }}
              onClick={() => {
                onAdd(spec.type);
              }}
              className="cursor-grab rounded-md border bg-background px-3 py-2 text-left text-sm shadow-sm hover:bg-accent focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
            >
              <span className="block font-medium">{spec.label}</span>
              <span className="block text-xs text-muted-foreground">{spec.description}</span>
            </button>
          ))}
        </div>
      ))}
    </nav>
  );
}
