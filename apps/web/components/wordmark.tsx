import { Workflow } from "lucide-react";

import { cn } from "@/lib/utils";

/** The product mark (a rounded tile with the flow glyph); with `withName`, the wordmark too. */
export function Wordmark({
  className,
  withName = true,
}: {
  className?: string;
  withName?: boolean;
}) {
  return (
    <span className={cn("inline-flex items-center gap-2.5", className)}>
      <span className="flex size-8 shrink-0 items-center justify-center rounded-lg bg-gradient-to-br from-indigo-500 to-violet-600 text-white shadow-sm">
        <Workflow aria-hidden="true" className="size-4" />
      </span>
      {withName && <span className="text-base font-semibold tracking-tight">AgentFlow</span>}
    </span>
  );
}
