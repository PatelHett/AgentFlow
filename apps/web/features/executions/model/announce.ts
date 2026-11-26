/** Throttled screen-reader announcements for live status changes (ADR-032). */

export type Counts = Record<string, number>;

const PHRASES: [status: string, phrase: string][] = [
  ["COMPLETED", "completed"],
  ["FAILED", "failed"],
  ["WAITING_APPROVAL", "waiting for approval"],
  ["CANCELLED", "cancelled"],
  ["RUNNING", "started"],
  ["SKIPPED", "skipped"],
];

/** How many Steps moved to each status between two snapshots (key to status). */
export function statusCounts(
  before: ReadonlyMap<string, string>,
  after: ReadonlyMap<string, string>,
): Counts {
  const counts: Counts = {};
  for (const [key, status] of after) {
    if (before.get(key) !== status) counts[status] = (counts[status] ?? 0) + 1;
  }
  return counts;
}

export function describeChanges(counts: Counts): string | null {
  const parts: string[] = [];
  for (const [status, phrase] of PHRASES) {
    const n = counts[status] ?? 0;
    if (n === 0) continue;
    parts.push(
      parts.length === 0
        ? `${String(n)} ${n === 1 ? "Step" : "Steps"} ${phrase}`
        : `${String(n)} ${phrase}`,
    );
  }
  return parts.length === 0 ? null : parts.join(", ");
}

/** Speaks at most once per interval; changes in between are folded into the next sentence. */
export class ThrottledAnnouncer {
  private pending: Counts = {};
  private last = -Infinity;

  constructor(
    private readonly speak: (sentence: string) => void,
    private readonly intervalMs = 2000,
  ) {}

  offer(counts: Counts, now: number): void {
    for (const [status, n] of Object.entries(counts)) {
      this.pending[status] = (this.pending[status] ?? 0) + n;
    }
    this.flushDue(now);
  }

  /** Whether something is waiting to be said. */
  get hasPending(): boolean {
    return Object.keys(this.pending).length > 0;
  }

  /** Speak the withheld changes if the interval has passed. Returns whether it spoke. */
  flushDue(now: number): boolean {
    if (!this.hasPending || now - this.last < this.intervalMs) return false;
    const sentence = describeChanges(this.pending);
    this.pending = {};
    if (sentence === null) return false;
    this.last = now;
    this.speak(sentence);
    return true;
  }
}
