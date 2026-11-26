/** Display formatting. Times come from server fields; only a running Step's duration uses `now`. */

export function formatDuration(ms: number): string {
  if (ms < 1000) return `${String(Math.round(ms))} ms`;
  const seconds = ms / 1000;
  if (seconds < 10) return `${seconds.toFixed(1)} s`;
  if (seconds < 60) return `${String(Math.round(seconds))} s`;
  const minutes = Math.floor(seconds / 60);
  return `${String(minutes)}m ${String(Math.round(seconds % 60)).padStart(2, "0")}s`;
}

export function formatTime(iso: string | null): string {
  if (iso === null) return "";
  const date = new Date(iso);
  return Number.isNaN(date.getTime()) ? "" : date.toLocaleTimeString("en-GB", { hour12: false });
}

export function formatDateTime(iso: string | null): string {
  if (iso === null) return "";
  const date = new Date(iso);
  return Number.isNaN(date.getTime()) ? "" : date.toLocaleString("en-GB", { hour12: false });
}

/** First line of a text, shortened, for one-line summaries. */
export function firstLine(text: string, max = 140): string {
  const line = text.split(/\r\n|\n|\r/, 1)[0] ?? "";
  return line.length > max ? `${line.slice(0, max)}…` : line;
}
