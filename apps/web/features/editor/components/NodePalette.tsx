import type { DragEvent } from "react";

import { NODE_SPECS, PALETTE_GROUPS, type NodeType } from "../model/catalog";
import type { Preset } from "../model/presets";

export const DRAG_MIME = "application/x-agentflow-node";

export interface NodePaletteProps {
  onAdd: (type: NodeType) => void;
  /** Presets (ADR-019): editor-only templates of tool and agent nodes. */
  presets?: Preset[];
  onAddPreset?: (preset: Preset) => void;
  /** Whether built-in Agent presets can obtain an Agent Version (needs the Agents feature). */
  agentPresetsAvailable?: boolean;
}

export function NodePalette({
  onAdd,
  presets = [],
  onAddPreset,
  agentPresetsAvailable = false,
}: NodePaletteProps) {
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
      {presets.length > 0 && (
        <div role="group" aria-label="Presets" className="flex flex-col gap-1.5">
          <h2 className="text-xs font-semibold uppercase tracking-wide text-muted-foreground">
            Presets
          </h2>
          {presets.map((preset) => {
            const unavailable = preset.kind === "agent" && !agentPresetsAvailable;
            return (
              <button
                key={preset.id}
                type="button"
                disabled={unavailable}
                onClick={() => {
                  onAddPreset?.(preset);
                }}
                className="rounded-md border bg-background px-3 py-2 text-left text-sm shadow-sm hover:bg-accent focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring disabled:cursor-not-allowed disabled:opacity-50"
              >
                <span className="block font-medium">{preset.label}</span>
                <span className="block text-xs text-muted-foreground">
                  {unavailable ? "Available once Agents are enabled" : preset.description}
                </span>
              </button>
            );
          })}
        </div>
      )}
    </nav>
  );
}
