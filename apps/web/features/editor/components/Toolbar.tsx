import { Network, Play, Redo2, Rocket, Save, ShieldCheck, Undo2 } from "lucide-react";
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
}

export const TEST_DISABLED_REASON =
  "Testing is unavailable: the execution API arrives with ADR-011, and the editor never runs workflows itself.";

interface ActionProps {
  label: string;
  icon: ReactNode;
  onClick: () => void;
  disabled?: boolean;
  shortcut?: string;
  variant?: "default" | "outline" | "ghost";
  describedBy?: string;
}

/** `aria-disabled` (not `disabled`) keeps the button focusable so its tooltip stays reachable. */
function Action({ label, icon, onClick, disabled, shortcut, variant, describedBy }: ActionProps) {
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
          <span id="test-disabled-reason" className="sr-only">
            {TEST_DISABLED_REASON}
          </span>
          <Tooltip>
            <TooltipTrigger asChild>
              <Button
                type="button"
                size="sm"
                variant="outline"
                aria-disabled
                aria-describedby="test-disabled-reason"
              >
                <Play aria-hidden />
                Test
              </Button>
            </TooltipTrigger>
            <TooltipContent>{TEST_DISABLED_REASON}</TooltipContent>
          </Tooltip>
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
