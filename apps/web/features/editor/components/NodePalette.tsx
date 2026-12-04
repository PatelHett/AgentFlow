import { ChevronDown, PanelLeftClose, PanelLeftOpen, Plus, Search, X } from "lucide-react";
import { useState, type DragEvent } from "react";

import { cn } from "@/lib/utils";

import { NODE_SPECS, type NodeSpec, type NodeType } from "../model/catalog";
import type { Preset } from "../model/presets";
import { NodeIcon, PALETTE_SECTIONS } from "./nodeVisuals";

export const DRAG_MIME = "application/x-agentflow-node";

export interface NodePaletteProps {
  onAdd: (type: NodeType) => void;
  /** Presets (ADR-019): editor-only templates of tool and agent nodes. */
  presets?: Preset[];
  onAddPreset?: (preset: Preset) => void;
  /** Whether built-in Agent presets can obtain an Agent Version (needs the Agents feature). */
  agentPresetsAvailable?: boolean;
}

const ITEM =
  "group flex w-full items-center gap-2.5 rounded-lg border border-transparent px-2 py-1.5 text-left text-sm transition-colors hover:border-border hover:bg-accent focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring";

function matches(query: string, ...texts: string[]): boolean {
  const q = query.trim().toLowerCase();
  return q === "" || texts.some((t) => t.toLowerCase().includes(q));
}

function SectionHeader({
  label,
  count,
  open,
  onToggle,
}: {
  label: string;
  count: number;
  open: boolean;
  onToggle: () => void;
}) {
  return (
    <h2>
      <button
        type="button"
        aria-expanded={open}
        aria-label={`${open ? "Collapse" : "Expand"} ${label}`}
        onClick={onToggle}
        className="flex w-full items-center gap-1 rounded px-1 py-1 text-xs font-semibold uppercase tracking-wide text-muted-foreground hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
      >
        <ChevronDown
          aria-hidden
          className={cn("size-3.5 transition-transform", !open && "-rotate-90")}
        />
        <span>{label}</span>
        <span className="ml-auto font-normal normal-case tracking-normal">{count}</span>
      </button>
    </h2>
  );
}

function NodeItem({ spec, onAdd }: { spec: NodeSpec; onAdd: (type: NodeType) => void }) {
  return (
    <button
      type="button"
      draggable
      title={`${spec.description}. Drag onto the canvas, or click to add.`}
      onDragStart={(event: DragEvent<HTMLButtonElement>) => {
        event.dataTransfer.setData(DRAG_MIME, spec.type);
        event.dataTransfer.effectAllowed = "copy";
      }}
      onClick={() => {
        onAdd(spec.type);
      }}
      className={cn(ITEM, "cursor-grab active:cursor-grabbing")}
    >
      <NodeIcon type={spec.type} size="sm" />
      <span className="min-w-0 flex-1">
        <span className="block truncate font-medium">{spec.label}</span>
        <span className="block truncate text-xs text-muted-foreground">{spec.description}</span>
      </span>
      <Plus
        aria-hidden
        className="size-4 shrink-0 text-muted-foreground opacity-0 transition-opacity group-hover:opacity-100 group-focus-visible:opacity-100"
      />
    </button>
  );
}

export function NodePalette({
  onAdd,
  presets = [],
  onAddPreset,
  agentPresetsAvailable = false,
}: NodePaletteProps) {
  const [query, setQuery] = useState("");
  const [hidden, setHidden] = useState(false);
  const [collapsed, setCollapsed] = useState<Record<string, boolean>>({});
  const searching = query.trim() !== "";

  if (hidden) {
    return (
      <nav aria-label="Node palette" className="flex shrink-0 flex-col border-r bg-card p-2">
        <button
          type="button"
          aria-label="Show node palette"
          title="Show node palette"
          onClick={() => {
            setHidden(false);
          }}
          className="inline-flex size-8 items-center justify-center rounded-md text-muted-foreground hover:bg-accent hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
        >
          <PanelLeftOpen aria-hidden className="size-4" />
        </button>
      </nav>
    );
  }

  const sections = PALETTE_SECTIONS.map((section) => ({
    section,
    specs: section.groups.flatMap((group) =>
      NODE_SPECS.filter(
        (spec) => spec.group === group && matches(query, spec.label, spec.description, spec.type),
      ),
    ),
  })).filter(({ specs }) => specs.length > 0);
  const shownPresets = presets.filter((p) => matches(query, p.label, p.description));
  const toggle = (id: string) => {
    setCollapsed((current) => ({ ...current, [id]: !current[id] }));
  };
  // While searching every match is shown: a collapsed section would hide a result.
  const isOpen = (id: string) => searching || !collapsed[id];

  return (
    <nav aria-label="Node palette" className="flex w-64 shrink-0 flex-col border-r bg-card">
      <div className="flex items-center justify-between px-3 pt-3">
        <p className="text-sm font-semibold">Add a step</p>
        <button
          type="button"
          aria-label="Hide node palette"
          title="Hide node palette"
          onClick={() => {
            setHidden(true);
          }}
          className="inline-flex size-7 items-center justify-center rounded-md text-muted-foreground hover:bg-accent hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
        >
          <PanelLeftClose aria-hidden className="size-4" />
        </button>
      </div>
      <div className="relative px-3 pt-2 pb-1">
        <Search
          aria-hidden
          className="pointer-events-none absolute top-1/2 left-5.5 mt-0.5 size-4 -translate-y-1/2 text-muted-foreground"
        />
        <input
          type="search"
          aria-label="Search nodes"
          placeholder="Search nodes…"
          value={query}
          onChange={(event) => {
            setQuery(event.target.value);
          }}
          className="flex h-9 w-full rounded-md border border-input bg-background pr-8 pl-8 text-sm shadow-sm placeholder:text-muted-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring [&::-webkit-search-cancel-button]:appearance-none"
        />
        {searching && (
          <button
            type="button"
            aria-label="Clear search"
            onClick={() => {
              setQuery("");
            }}
            className="absolute top-1/2 right-5 mt-0.5 inline-flex size-5 -translate-y-1/2 items-center justify-center rounded text-muted-foreground hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
          >
            <X aria-hidden className="size-3.5" />
          </button>
        )}
      </div>
      <p className="px-3 pb-2 text-xs text-muted-foreground">
        Click to add, or drag onto the canvas.
      </p>

      <div className="flex min-h-0 flex-1 flex-col gap-3 overflow-y-auto px-2 pb-3">
        {sections.map(({ section, specs }) => (
          <div key={section.id} role="group" aria-label={section.label}>
            <SectionHeader
              label={section.label}
              count={specs.length}
              open={isOpen(section.id)}
              onToggle={() => {
                toggle(section.id);
              }}
            />
            {isOpen(section.id) && (
              <div className="mt-0.5 flex flex-col gap-0.5">
                {specs.map((spec) => (
                  <NodeItem key={spec.type} spec={spec} onAdd={onAdd} />
                ))}
              </div>
            )}
          </div>
        ))}

        {shownPresets.length > 0 && (
          <div role="group" aria-label="Presets">
            <SectionHeader
              label="Presets"
              count={shownPresets.length}
              open={isOpen("presets")}
              onToggle={() => {
                toggle("presets");
              }}
            />
            {isOpen("presets") && (
              <div className="mt-0.5 flex flex-col gap-0.5">
                {shownPresets.map((preset) => {
                  const unavailable = preset.kind === "agent" && !agentPresetsAvailable;
                  return (
                    <button
                      key={preset.id}
                      type="button"
                      disabled={unavailable}
                      onClick={() => {
                        onAddPreset?.(preset);
                      }}
                      className={cn(ITEM, "disabled:cursor-not-allowed disabled:opacity-50")}
                    >
                      <NodeIcon
                        type={preset.kind === "agent" ? "agent.run" : "action.tool"}
                        size="sm"
                      />
                      <span className="min-w-0 flex-1">
                        <span className="block truncate font-medium">{preset.label}</span>
                        <span className="block truncate text-xs text-muted-foreground">
                          {unavailable ? "Available once Agents are enabled" : preset.description}
                        </span>
                      </span>
                    </button>
                  );
                })}
              </div>
            )}
          </div>
        )}

        {sections.length === 0 && shownPresets.length === 0 && (
          <p className="px-2 py-6 text-center text-sm text-muted-foreground">
            No nodes match “{query.trim()}”.
          </p>
        )}
      </div>
    </nav>
  );
}
