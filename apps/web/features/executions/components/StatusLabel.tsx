import {
  Ban,
  CheckCircle2,
  Circle,
  CircleDashed,
  HelpCircle,
  Hourglass,
  Loader2,
  MinusCircle,
  XCircle,
  type LucideIcon,
} from "lucide-react";

import { escapeText } from "../model/payload";
import type { ExecutionStatus, StepStatus } from "../model/schemas";

type Status = StepStatus | ExecutionStatus;

const LABELS: Record<Status, string> = {
  PENDING: "Pending",
  RUNNING: "Running",
  WAITING_APPROVAL: "Waiting for approval",
  COMPLETED: "Completed",
  FAILED: "Failed",
  SKIPPED: "Skipped",
  CANCELLED: "Cancelled",
  UNKNOWN: "Unknown",
};

const ICONS: Record<Status, LucideIcon> = {
  PENDING: CircleDashed,
  RUNNING: Loader2,
  WAITING_APPROVAL: Hourglass,
  COMPLETED: CheckCircle2,
  FAILED: XCircle,
  SKIPPED: MinusCircle,
  CANCELLED: Ban,
  UNKNOWN: HelpCircle,
};

export const COLOURS: Record<Status, string> = {
  PENDING: "text-muted-foreground",
  RUNNING: "text-blue-700 dark:text-blue-300",
  WAITING_APPROVAL: "text-amber-700 dark:text-amber-300",
  COMPLETED: "text-emerald-700 dark:text-emerald-300",
  FAILED: "text-red-700 dark:text-red-300",
  SKIPPED: "text-muted-foreground",
  CANCELLED: "text-muted-foreground",
  UNKNOWN: "text-muted-foreground",
};

export const statusLabel = (status: Status): string => LABELS[status];

/** Status as an icon plus a text label: never colour alone. An unknown value is shown escaped. */
export function StatusLabel({ status, raw }: { status: Status; raw?: string }) {
  const Icon = ICONS[status] ?? Circle;
  const spin = status === "RUNNING" ? "motion-safe:animate-spin" : "";
  return (
    <span className={`inline-flex items-center gap-1 text-xs font-medium ${COLOURS[status]}`}>
      <Icon aria-hidden="true" className={`h-3.5 w-3.5 ${spin}`} />
      <span>{LABELS[status]}</span>
      {status === "UNKNOWN" && raw ? (
        <span className="font-mono font-normal">({escapeText(raw).slice(0, 40)})</span>
      ) : null}
    </span>
  );
}
