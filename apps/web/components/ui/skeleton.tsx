import type { ComponentProps } from "react";

import { cn } from "@/lib/utils";

/** A grey placeholder block in the shape of content that is still loading. */
export function Skeleton({ className, ...props }: ComponentProps<"div">) {
  return (
    <div
      aria-hidden="true"
      className={cn("animate-pulse rounded-md bg-muted motion-reduce:animate-none", className)}
      {...props}
    />
  );
}

/**
 * Placeholder rows for a list or card that is loading. Screen readers hear the label once; it is
 * not a live status region, so it never competes with a page's own status messages.
 */
export function SkeletonList({
  rows = 3,
  label = "Loading",
  className,
}: {
  rows?: number;
  label?: string;
  className?: string;
}) {
  return (
    <div aria-busy="true" className={cn("divide-y rounded-xl border bg-card shadow-sm", className)}>
      <span className="sr-only">{label}</span>
      {Array.from({ length: rows }, (_, index) => (
        <div key={index} data-skeleton-row="" className="flex items-center gap-3 px-5 py-4">
          <Skeleton className="size-9 shrink-0 rounded-lg" />
          <div className="flex-1 space-y-2">
            <Skeleton className="h-3.5 w-2/5" />
            <Skeleton className="h-3 w-3/5" />
          </div>
          <Skeleton className="h-7 w-16" />
        </div>
      ))}
    </div>
  );
}
