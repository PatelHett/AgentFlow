import { Network, Play, Redo2, Rocket, Save, ShieldCheck, Sparkles, Undo2 } from "lucide-react";
import type { ReactNode } from "react";

import { Button } from "@/components/ui/button";
import { Tooltip, TooltipContent, TooltipProvider, TooltipTrigger } from "@/components/ui/tooltip";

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
}

export const TEST_DISABLED_REASON = "Save the workflow first: Test runs the latest saved version.";

interface ActionProps {
  label: string;
  icon: ReactNode;
  onClick: () => void;
  disabled?: boolean;
  shortcut?: string;
  variant?: "default" | "outline" | "ghost";
  describedBy?: string;
  /** Makes the action a toggle button. */
  pressed?: boolean;
}

/** `aria-disabled` (not `disabled`) keeps the button focusable so its tooltip stays reachable. */
function Action({
  label,
  icon,
  onClick,
  disabled,
  shortcut,
  variant,
  describedBy,
  pressed,
}: ActionProps) {
  return (
    <Tooltip>
      <TooltipTrigger asChild>
        <Button
          type="button"
          size="sm"
          variant={variant ?? "outline"}
          aria-disabled={disabled ? true : undefined}
          aria-keyshortcuts={shortcut}
          aria-describedby={describedBy}
          aria-pressed={pressed}
          onClick={() => {
            if (!disabled) onClick();
          }}
        >
          {icon}
          {label}
        </Button>
      </TooltipTrigger>
      <TooltipContent>{shortcut ? `${label} (${shortcut})` : label}</TooltipContent>
    </Tooltip>
  );
}

export function Toolbar(props: ToolbarProps) {
  const { dirty, busy } = props;
  return (
    <TooltipProvider delayDuration={300}>
      <header className="flex flex-wrap items-center gap-x-4 gap-y-2 border-b bg-card px-4 py-2">
        <div className="min-w-0">
          <h1 className="truncate text-base font-semibold">{props.title}</h1>
          <p className="text-xs text-muted-foreground">
            {props.version === null ? "Draft (not saved yet)" : `Version ${String(props.version)}`}
          </p>
        </div>
        <p
          role="status"
          className={dirty ? "text-xs font-medium text-amber-700" : "text-xs text-muted-foreground"}
        >
          {dirty ? "Unsaved changes" : "All changes saved"}
        </p>
        <div
          role="toolbar"
          aria-label="Workflow actions"
          className="ml-auto flex flex-wrap items-center gap-2"
        >
          {props.onToggleAssistant && (
            <Action
              label="AI assistant"
              icon={<Sparkles aria-hidden />}
              onClick={props.onToggleAssistant}
              pressed={props.assistantOpen ?? false}
              variant={props.assistantOpen ? "default" : "outline"}
            />
          )}
          <Action
            label="Undo"
            icon={<Undo2 aria-hidden />}
            onClick={props.onUndo}
            disabled={!props.canUndo}
            shortcut="Control+Z"
          />
          <Action
            label="Redo"
            icon={<Redo2 aria-hidden />}
            onClick={props.onRedo}
            disabled={!props.canRedo}
            shortcut="Control+Shift+Z"
          />
          <Action
            label="Auto-layout"
            icon={<Network aria-hidden />}
            onClick={props.onAutoLayout}
            shortcut="Control+Shift+L"
          />
          <Action
            label="Validate"
            icon={<ShieldCheck aria-hidden />}
            onClick={props.onValidate}
            disabled={busy}
          />
          <Action
            label="Test"
            icon={<Play aria-hidden />}
            onClick={props.onTest}
            disabled={busy || dirty || props.version === null}
            describedBy="test-disabled-reason"
          />
          <span id="test-disabled-reason" className="sr-only">
            {dirty || props.version === null
              ? TEST_DISABLED_REASON
              : "Runs the latest saved version"}
          </span>
          <Action
            label="Save"
            icon={<Save aria-hidden />}
            onClick={props.onSave}
            disabled={!dirty || busy}
            shortcut="Control+S"
          />
          <Action
            label="Publish"
            icon={<Rocket aria-hidden />}
            onClick={props.onPublish}
            disabled={busy}
            variant="default"
          />
        </div>
      </header>
    </TooltipProvider>
  );
}
