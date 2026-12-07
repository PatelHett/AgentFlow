"use client";

import { useEffect, useState } from "react";

import { countPendingApprovals } from "./api";

export const POLL_MS = 30_000;

/**
 * The number of pending approvals, for the sidebar. Polls every 30 s; shows nothing at zero or
 * before the first answer, and ignores errors (the last good count stays).
 */
export function PendingApprovalsBadge({
  organizationId,
  count = countPendingApprovals,
}: {
  organizationId: string;
  count?: (organizationId: string) => Promise<number>;
}) {
  const [pending, setPending] = useState(0);

  useEffect(() => {
    const live = { cancelled: false };
    const load = () => {
      count(organizationId).then(
        (n) => {
          if (!live.cancelled) setPending(n);
        },
        () => undefined,
      );
    };
    load();
    const timer = setInterval(load, POLL_MS);
    return () => {
      live.cancelled = true;
      clearInterval(timer);
    };
  }, [count, organizationId]);

  if (pending <= 0) return null;
  return (
    <span className="ml-auto inline-flex min-w-5 items-center justify-center rounded-full bg-amber-500/15 px-1.5 text-[11px] font-semibold tabular-nums text-amber-800 dark:text-amber-300">
      <span aria-hidden="true">{pending > 99 ? "99+" : String(pending)}</span>
      <span className="sr-only">{`${String(pending)} waiting`}</span>
    </span>
  );
}
