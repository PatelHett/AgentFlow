import { AlertTriangle, CheckCircle2, Info, XCircle, type LucideIcon } from "lucide-react";
import type { ReactNode } from "react";

import { cn } from "@/lib/utils";

type AlertTone = "danger" | "warning" | "success" | "info";

const TONES: Record<AlertTone, { box: string; icon: string; Icon: LucideIcon }> = {
  danger: {
    box: "border-red-600/30 bg-red-500/5 text-red-900 dark:border-red-400/30 dark:text-red-200",
    icon: "text-red-600 dark:text-red-400",
    Icon: XCircle,
  },
  warning: {
    box: "border-amber-600/30 bg-amber-500/5 text-amber-900 dark:border-amber-400/30 dark:text-amber-200",
    icon: "text-amber-600 dark:text-amber-400",
    Icon: AlertTriangle,
  },
  success: {
    box: "border-emerald-600/30 bg-emerald-500/5 text-emerald-900 dark:border-emerald-400/30 dark:text-emerald-200",
    icon: "text-emerald-600 dark:text-emerald-400",
    Icon: CheckCircle2,
  },
  info: {
    box: "border-border bg-muted/50 text-foreground",
    icon: "text-muted-foreground",
    Icon: Info,
  },
};

export interface AlertProps {
  tone?: AlertTone;
  title?: ReactNode;
  children?: ReactNode;
  /** The next step: a retry button or a link that fixes the problem. */
  action?: ReactNode;
  /**
   * Danger and warning default to `alert`, success and info to `status`; pass `note` for static
   * guidance that should not be announced.
   */
  role?: "alert" | "status" | "note";
  className?: string;
}

/** A message box. Errors say what happened and offer the next step. */
export function Alert({ tone = "info", title, children, action, role, className }: AlertProps) {
  const { box, icon, Icon } = TONES[tone];
  const liveRole = role ?? (tone === "danger" || tone === "warning" ? "alert" : "status");
  return (
    <div
      role={liveRole}
      className={cn("flex gap-3 rounded-lg border px-4 py-3 text-sm", box, className)}
    >
      <Icon aria-hidden="true" className={cn("mt-0.5 size-4 shrink-0", icon)} />
      <div className="min-w-0 flex-1 space-y-1">
        {title && <p className="font-medium">{title}</p>}
        {children && <div>{children}</div>}
        {action && <div className="flex flex-wrap gap-2 pt-1">{action}</div>}
      </div>
    </div>
  );
}
