import {
  Bot,
  BrainCircuit,
  Clock,
  Flag,
  Globe,
  Merge,
  MousePointerClick,
  Repeat,
  Shuffle,
  Split,
  UserCheck,
  Webhook,
  Wrench,
  type LucideIcon,
} from "lucide-react";

import { cn } from "@/lib/utils";

import {
  branchCases,
  specFor,
  type NodeType,
  type PaletteGroup,
  type WorkflowNode,
} from "../model/catalog";

/** How the palette and the node cards group node types: by what a person is looking for. */
export type SectionId = "triggers" | "ai" | "tools" | "logic" | "output";

export interface PaletteSection {
  id: SectionId;
  label: string;
  /** The catalog groups shown in this section, in order. */
  groups: PaletteGroup[];
  /** Icon tile colours (light and dark). */
  tile: string;
  /** Minimap fill for nodes of this section. */
  minimap: string;
}

export const PALETTE_SECTIONS: PaletteSection[] = [
  {
    id: "triggers",
    label: "Triggers",
    groups: ["triggers"],
    tile: "bg-emerald-100 text-emerald-700 dark:bg-emerald-950 dark:text-emerald-300",
    minimap: "#10b981",
  },
  {
    id: "ai",
    label: "AI",
    groups: ["agents"],
    tile: "bg-violet-100 text-violet-700 dark:bg-violet-950 dark:text-violet-300",
    minimap: "#8b5cf6",
  },
  {
    id: "tools",
    label: "Tools",
    groups: ["actions"],
    tile: "bg-sky-100 text-sky-700 dark:bg-sky-950 dark:text-sky-300",
    minimap: "#0ea5e9",
  },
  {
    id: "logic",
    label: "Logic",
    groups: ["conditions", "control", "approvals"],
    tile: "bg-amber-100 text-amber-700 dark:bg-amber-950 dark:text-amber-300",
    minimap: "#f59e0b",
  },
  {
    id: "output",
    label: "Output",
    groups: ["outputs"],
    tile: "bg-slate-200 text-slate-700 dark:bg-slate-800 dark:text-slate-200",
    minimap: "#64748b",
  },
];

export function sectionFor(type: NodeType): PaletteSection {
  const group = specFor(type).group;
  const section = PALETTE_SECTIONS.find((s) => s.groups.includes(group));
  if (!section) throw new Error(`no palette section for ${type}`);
  return section;
}

const ICONS: Record<NodeType, LucideIcon> = {
  "trigger.manual": MousePointerClick,
  "trigger.schedule": Clock,
  "trigger.webhook": Webhook,
  "agent.run": Bot,
  "agent.llm": BrainCircuit,
  "action.http": Globe,
  "action.tool": Wrench,
  "action.transform": Shuffle,
  "condition.branch": Split,
  "control.join": Merge,
  "control.for_each": Repeat,
  "approval.human": UserCheck,
  output: Flag,
};

/** The coloured category icon of a node type. */
export function NodeIcon({
  type,
  size = "md",
  className,
}: {
  type: NodeType;
  size?: "sm" | "md";
  className?: string;
}) {
  const Icon = ICONS[type];
  return (
    <span
      aria-hidden
      className={cn(
        "inline-flex shrink-0 items-center justify-center rounded-md",
        size === "sm" ? "size-7 [&_svg]:size-3.5" : "size-9 [&_svg]:size-4",
        sectionFor(type).tile,
        className,
      )}
    >
      <Icon />
    </span>
  );
}

export interface ConfigSummary {
  text: string;
  /** The node still needs a required setting. */
  missing: boolean;
}

function short(text: string, max = 48): string {
  const oneLine = text.replace(/\s+/g, " ").trim();
  return oneLine.length > max ? `${oneLine.slice(0, max - 1)}…` : oneLine;
}

const set = (text: string): ConfigSummary => ({ text, missing: false });
const unset = (text: string): ConfigSummary => ({ text, missing: true });

/** One short line telling what a node is set up to do, shown on its canvas card. */
export function configSummary(node: WorkflowNode): ConfigSummary {
  switch (node.type) {
    case "trigger.manual":
      return set("Started by hand");
    case "trigger.webhook":
      return set("Started by a signed request");
    case "trigger.schedule": {
      const { cron, timezone } = node.config;
      if (!cron) return unset("No schedule yet");
      return set(timezone ? `${cron} (${timezone})` : cron);
    }
    case "action.http":
      return node.config.url
        ? set(short(`${node.config.method} ${node.config.url}`))
        : unset(`${node.config.method} · no URL yet`);
    case "action.tool":
      return node.config.tool ? set(node.config.tool) : unset("No tool chosen yet");
    case "action.transform":
      return node.config.expression
        ? set(short(node.config.expression))
        : unset("No expression yet");
    case "condition.branch": {
      const cases = branchCases(node.config);
      if (cases) {
        return set(`${String(cases.length)} ${cases.length === 1 ? "case" : "cases"} + else`);
      }
      const expression = (node.config as { expression?: string }).expression ?? "";
      return expression ? set(short(expression)) : unset("No condition yet");
    }
    case "control.join":
      return set(`Waits for ${node.config.policy ?? "all"} paths`);
    case "control.for_each": {
      const count = node.config.body.nodes.length;
      const label = `${String(count)} body ${count === 1 ? "node" : "nodes"}`;
      return node.config.items ? set(label) : unset(`${label} · no items yet`);
    }
    case "agent.llm":
      return node.config.prompt ? set(short(node.config.prompt)) : unset("No prompt yet");
    case "agent.run":
      return node.config.agent_version_id
        ? set(`Agent version ${short(node.config.agent_version_id, 12)}`)
        : unset("No agent chosen yet");
    case "approval.human":
      return node.config.prompt ? set(short(node.config.prompt)) : unset("No prompt yet");
    case "output":
      return set("Ends the workflow");
  }
}
