/** Number formatting for the dashboard. */
import { formatDuration } from "@/features/executions/components/format";

export const DASH = "–";

export interface Change {
  text: string;
  direction: "up" | "down" | "flat";
}

/** The change of a measure against the previous period of equal length. */
export function change(value: number | null, previous: number | null): Change {
  if (value === null || previous === null || (value === 0 && previous === 0)) {
    return { text: DASH, direction: "flat" };
  }
  if (previous === 0) return { text: "new", direction: "up" };
  const pct = ((value - previous) / Math.abs(previous)) * 100;
  if (Math.abs(pct) < 0.05) return { text: "0%", direction: "flat" };
  const size = Math.abs(pct);
  const digits = size >= 10 ? String(Math.round(size)) : size.toFixed(1).replace(/\.0$/, "");
  return pct > 0
    ? { text: `▲ ${digits}%`, direction: "up" }
    : { text: `▼ ${digits}%`, direction: "down" };
}

/** USD: two decimals, or up to four significant digits for amounts under a dollar. */
export function formatCost(value: string): string {
  const n = Number(value);
  if (!Number.isFinite(n)) return DASH;
  if (n !== 0 && Math.abs(n) < 1) {
    return `$${n.toLocaleString("en-US", { minimumFractionDigits: 2, maximumSignificantDigits: 4 })}`;
  }
  return `$${n.toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;
}

export const formatTokens = (n: number): string => n.toLocaleString("en-US");

export function formatPercent(rate: number | null): string {
  if (rate === null) return DASH;
  const tenths = Math.round(rate * 1000) / 10;
  return `${Number.isInteger(tenths) ? String(tenths) : tenths.toFixed(1)}%`;
}

export const formatMs = (ms: number | null): string => (ms === null ? DASH : formatDuration(ms));
