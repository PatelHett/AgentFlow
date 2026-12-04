const FORMAT = new Intl.RelativeTimeFormat("en", { numeric: "auto" });

/** "5 minutes ago", "yesterday"; the plain date after 30 days; "" for an invalid value. */
export function formatRelative(iso: string, now: Date = new Date()): string {
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return "";
  const seconds = Math.round((date.getTime() - now.getTime()) / 1000);
  const abs = Math.abs(seconds);
  if (abs < 60) return "just now";
  if (abs < 3600) return FORMAT.format(Math.round(seconds / 60), "minute");
  if (abs < 86400) return FORMAT.format(Math.round(seconds / 3600), "hour");
  if (abs < 30 * 86400) return FORMAT.format(Math.round(seconds / 86400), "day");
  return date.toISOString().slice(0, 10);
}
