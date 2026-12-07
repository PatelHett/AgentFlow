import {
  ArrowLeft,
  Network,
  Play,
  Redo2,
  Rocket,
  Save,
  ShieldCheck,
  Sparkles,
  Undo2,
} from "lucide-react";
import Link from "next/link";
import type { ReactNode } from "react";

import { Button } from "@/components/ui/button";
import { Tooltip, TooltipContent, TooltipProvider, TooltipTrigger } from "@/components/ui/tooltip";
import { cn } from "@/lib/utils";

export interface ToolbarProps {
  title: string;
  /** Latest saved version number, or null for a workflow that has never been saved. */
  version: number | null;
  dirty: boolean;
  /** A server request is in flight. */
  busy: boolean;
  canUndo: boolean;
  canRedo: boolean;
  onSave: () => void;
  onValidate: () => void;
  onPublish: () => void;
  onUndo: () => void;
  onRedo: () => void;
  onAutoLayout: () => void;
  /** Start one execution of the saved version. */
  onTest: () => void;
  /** The AI assistant panel (ADR-034); the toggle is shown only when this is given. */
  onToggleAssistant?: () => void;
  assistantOpen?: boolean;
  /** Optional navigation (e.g. Editor | Executions tabs), shown between the title and the actions. */
  tabs?: ReactNode;
  /** Shown after Publish, set apart (e.g. Delete workflow). */
  trailing?: ReactNode;
}

export const TEST_DISABLED_REASON = "Save the workflow first: Test runs the latest saved version.";
const BUSY_REASON = "Wait for the current request to finish.";

/** "Control+Shift+Z" as people read it on their keyboard: ⌘⇧Z on a Mac, Ctrl+Shift+Z elsewhere. */
function shortcutHint(shortcut: string): string {
  const mac = typeof navigator !== "undefined" && /mac|iphone|ipad/i.test(navigator.userAgent);
  if (!mac) return shortcut.replace("Control", "Ctrl");
  return shortcut
    .split("+")
    .map((part) => ({ Control: "⌘", Shift: "⇧", Alt: "⌥" })[part] ?? part)
    .join("");
}

interface ActionProps {
  label: string;
  icon: ReactNode;
  onClick: () => void;
  /** Why the action cannot run now; the action is disabled while this is set. */
  disabledReason?: string | undefined;
  shortcut?: string;
  variant?: "default" | "outline" | "ghost";
  describedBy?: string;
  /** Makes the action a toggle button. */
  pressed?: boolean;
  /** Hide the text label (the button keeps it as its accessible name). */
  iconOnly?: boolean;
  /** Keep the text label on narrow screens too (primary actions). */
  keepLabel?: boolean;
  /** What the tooltip says while the action is enabled. */
  hint?: string;
  className?: string;
}

/** `aria-disabled` (not `disabled`) keeps the button focusable so its tooltip stays reachable. */
function Action({
  label,
  icon,
  onClick,
  disabledReason,
  shortcut,
  variant,
  describedBy,
  pressed,
  iconOnly,
  keepLabel,
  hint,
  className,
}: ActionProps) {
  const disabled = disabledReason !== undefined;
  return (
    <Tooltip>
      <TooltipTrigger asChild>
        <Button
          type="button"
          size="sm"
          variant={variant ?? "outline"}
          aria-label={label}
          aria-disabled={disabled ? true : undefined}
          aria-keyshortcuts={shortcut}
          aria-describedby={describedBy}
          aria-pressed={pressed}
          className={cn(iconOnly && "w-8 px-0", className)}
          onClick={() => {
            if (!disabled) onClick();
          }}
        >
          {icon}
          {!iconOnly && <span className={keepLabel ? undefined : "hidden lg:inline"}>{label}</span>}
        </Button>
      </TooltipTrigger>
      <TooltipContent>
        <span className="font-medium">{label}</span>
        {shortcut && (
          <kbd className="ml-2 rounded border border-primary-foreground/30 px-1 font-sans text-[10px]">
            {shortcutHint(shortcut)}
          </kbd>
        )}
        {(disabledReason ?? hint) && (
          <span className="mt-0.5 block opacity-80">{disabledReason ?? hint}</span>
        )}
      </TooltipContent>
    </Tooltip>
  );
}

function Divider() {
  return <span aria-hidden className="mx-1 h-6 w-px bg-border" />;
}

export function Toolbar(props: ToolbarProps) {
  const { dirty, busy } = props;
  const neverSaved = props.version === null;
  const busyReason = busy ? BUSY_REASON : undefined;
  return (
    <TooltipProvider delayDuration={300}>
      <header className="flex min-h-14 flex-wrap items-center gap-x-3 gap-y-2 border-b bg-card px-3 py-2">
        <Link
          href="/workflows"
          aria-label="Back to workflows"
          className="inline-flex h-8 items-center gap-1.5 rounded-md px-2 text-sm text-muted-foreground transition-colors hover:bg-accent hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
        >
          <ArrowLeft aria-hidden className="size-4" />
          <span className="hidden sm:inline">Workflows</span>
        </Link>
        <Divider />
        <div className="flex min-w-0 items-center gap-2">
          <h1 className="truncate text-base font-semibold" title={props.title}>
            {props.title}
          </h1>
          <span className="shrink-0 rounded-full border bg-muted px-2 py-0.5 text-xs font-medium text-muted-foreground">
            {neverSaved ? "Draft (not saved yet)" : `Version ${String(props.version)}`}
          </span>
          <p
            role="status"
            className={cn(
              "inline-flex shrink-0 items-center gap-1.5 rounded-full px-2 py-0.5 text-xs font-medium",
              dirty
                ? "bg-amber-100 text-amber-800 dark:bg-amber-950 dark:text-amber-300"
                : "bg-emerald-50 text-emerald-700 dark:bg-emerald-950 dark:text-emerald-300",
            )}
          >
            <span
              aria-hidden
              className={cn("size-1.5 rounded-full", dirty ? "bg-amber-500" : "bg-emerald-500")}
            />
            {dirty ? "Unsaved changes" : "All changes saved"}
          </p>
        </div>

        {props.tabs}

        <div
          role="toolbar"
          aria-label="Workflow actions"
          className="ml-auto flex flex-wrap items-center gap-1.5"
        >
          <div className="flex items-center gap-0.5 rounded-md border bg-background p-0.5">
            <Action
              label="Undo"
              icon={<Undo2 aria-hidden />}
              onClick={props.onUndo}
              disabledReason={props.canUndo ? undefined : "Nothing to undo."}
              shortcut="Control+Z"
              variant="ghost"
              iconOnly
              className="h-7"
            />
            <Action
              label="Redo"
              icon={<Redo2 aria-hidden />}
              onClick={props.onRedo}
              disabledReason={props.canRedo ? undefined : "Nothing to redo."}
              shortcut="Control+Shift+Z"
              variant="ghost"
              iconOnly
              className="h-7"
            />
            <Action
              label="Tidy up"
              icon={<Network aria-hidden />}
              onClick={props.onAutoLayout}
              shortcut="Control+Shift+L"
              hint="Arrange the nodes neatly from left to right."
              variant="ghost"
              className="h-7"
            />
          </div>
          {props.onToggleAssistant && (
            <Action
              label="AI assistant"
              icon={<Sparkles aria-hidden />}
              onClick={props.onToggleAssistant}
              pressed={props.assistantOpen ?? false}
              hint={props.assistantOpen ? "Close the assistant." : "Describe a workflow in words."}
              className={cn(
                props.assistantOpen &&
                  "border-violet-300 bg-violet-50 text-violet-800 hover:bg-violet-100 dark:border-violet-800 dark:bg-violet-950 dark:text-violet-200",
              )}
            />
          )}
          <Divider />
          <Action
            label="Validate"
            icon={<ShieldCheck aria-hidden />}
            onClick={props.onValidate}
            disabledReason={busyReason}
            hint="Check the workflow for problems without saving."
          />
          <Action
            label="Save"
            icon={<Save aria-hidden />}
            onClick={props.onSave}
            disabledReason={busyReason ?? (dirty ? undefined : "No unsaved changes.")}
            shortcut="Control+S"
          />
          <Action
            label="Test run"
            icon={<Play aria-hidden />}
            onClick={props.onTest}
            disabledReason={dirty || neverSaved ? TEST_DISABLED_REASON : busyReason}
            describedBy="test-disabled-reason"
            keepLabel
            className="border-emerald-600/40 text-emerald-700 hover:bg-emerald-50 hover:text-emerald-800 dark:text-emerald-300 dark:hover:bg-emerald-950"
          />
          <span id="test-disabled-reason" className="sr-only">
            {dirty || neverSaved ? TEST_DISABLED_REASON : "Runs the latest saved version"}
          </span>
          <Action
            label="Publish"
            icon={<Rocket aria-hidden />}
            onClick={props.onPublish}
            disabledReason={busyReason}
            hint="Validate, then save a new immutable version."
            variant="default"
            keepLabel
          />
          {props.trailing && (
            <>
              <span aria-hidden className="mx-1 h-6 w-px bg-border" />
              {props.trailing}
            </>
          )}
        </div>
      </header>
    </TooltipProvider>
  );
}
