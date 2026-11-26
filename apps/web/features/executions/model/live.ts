/**
 * Following a live Execution (ADR-032): the SSE stream through the BFF, resuming by `seq`.
 *
 * The stream is read with `fetch`, not `EventSource`, so reconnecting is ours to control. The BFF
 * route authenticates upstream with the session's bearer header, so there is no stream token and
 * no secret in the URL: only the opaque resume position (`last_event_id`). Nothing here logs
 * URLs, bodies or errors.
 */
import {
  parseEvent,
  TERMINAL_EXECUTION,
  type ExecutionDetail,
  type ExecutionInfo,
} from "./schemas";
import { applyEvents, reconcile, type TimelineState } from "./timeline";

export const MAX_ATTEMPTS = 10;
export const BACKOFF_MIN_MS = 1000;
export const BACKOFF_MAX_MS = 30_000;

export type LiveStatus =
  "idle" | "connecting" | "live" | "interrupted" | "paused" | "ended" | "unauthorized" | "denied";

export const shouldFollow = (execution: ExecutionInfo): boolean =>
  !TERMINAL_EXECUTION.includes(execution.rawStatus);

/** 1 s doubling to 30 s, with +-25% jitter (`random` returns 0..1). */
export function backoffDelay(attempt: number, random: () => number = Math.random): number {
  const base = Math.min(BACKOFF_MAX_MS, BACKOFF_MIN_MS * 2 ** Math.max(0, attempt - 1));
  return Math.round(base * (0.75 + 0.5 * random()));
}

export interface SseFrame {
  id: string | null;
  event: string;
  data: string;
}

/** An incremental Server-Sent Events parser (comments and unknown fields are ignored). */
export function parseSse(onFrame: (frame: SseFrame) => void) {
  let buffer = "";
  return {
    push(chunk: string): void {
      buffer += chunk;
      for (;;) {
        const match = /\r\n\r\n|\n\n|\r\r/.exec(buffer);
        if (match === null) return;
        const block = buffer.slice(0, match.index);
        buffer = buffer.slice(match.index + match[0].length);
        let id: string | null = null;
        let event = "message";
        const data: string[] = [];
        for (const line of block.split(/\r\n|\n|\r/)) {
          if (line === "" || line.startsWith(":")) continue;
          const colon = line.indexOf(":");
          const field = colon === -1 ? line : line.slice(0, colon);
          const value = colon === -1 ? "" : line.slice(colon + 1).replace(/^ /, "");
          if (field === "id") id = value;
          else if (field === "event") event = value;
          else if (field === "data") data.push(value);
        }
        if (data.length > 0 || event === "end") onFrame({ id, event, data: data.join("\n") });
      }
    },
  };
}

export interface LiveDeps {
  openStream(lastEventId: number, signal: AbortSignal): Promise<Response>;
  fetchDetail(): Promise<ExecutionDetail>;
  sleep(ms: number, signal: AbortSignal): Promise<void>;
  random?: () => number;
  initial: TimelineState;
  onChange(state: TimelineState, status: LiveStatus, retryInMs: number | null): void;
}

class Interrupted extends Error {}

function endWantsReconnect(data: string): boolean {
  try {
    return (JSON.parse(data) as { reconnect?: unknown }).reconnect === true;
  } catch {
    return false;
  }
}

export class LiveFollower {
  droppedFrames = 0;
  private state: TimelineState;
  private status: LiveStatus = "idle";
  private abort = new AbortController();
  private running = false;
  private opens = 0;

  constructor(private readonly deps: LiveDeps) {
    this.state = deps.initial;
  }

  private emit(status: LiveStatus, retryInMs: number | null = null): void {
    this.status = status;
    this.deps.onChange(this.state, status, retryInMs);
  }

  get current(): LiveStatus {
    return this.status;
  }

  stop(): void {
    this.abort.abort();
  }

  /** Manual "Retry" after live updates were paused. */
  retry(): Promise<void> {
    return this.start();
  }

  /** Runs until the Execution ends, live updates pause, access is lost or `stop` is called. */
  async start(): Promise<void> {
    if (this.running) return;
    this.running = true;
    this.abort = new AbortController();
    const { signal } = this.abort;
    let failures = 0;
    let forbidden = 0;
    try {
      while (!signal.aborted) {
        this.emit(failures > 0 ? "interrupted" : "connecting");
        let outcome: "ended" | "reconnect" | "dropped" | "unauthorized" | "forbidden" | "bad";
        try {
          outcome = await this.connect(signal, () => {
            failures = 0; // a frame arrived: the connection is healthy again
          });
        } catch {
          if (this.abort.signal.aborted) return;
          outcome = "dropped";
        }
        if (outcome === "ended") {
          await this.reconcile();
          this.emit("ended");
          return;
        }
        if (outcome === "reconnect") continue;
        if (outcome === "unauthorized") {
          this.emit("unauthorized");
          return;
        }
        if (outcome === "forbidden") {
          forbidden += 1;
          if (forbidden >= 2) {
            this.emit("denied");
            return;
          }
          continue; // one silent retry
        }
        failures += 1;
        if (failures >= MAX_ATTEMPTS) {
          this.emit("paused");
          return;
        }
        const delay = backoffDelay(failures, this.deps.random);
        this.emit("interrupted", delay);
        await this.deps.sleep(delay, signal);
      }
    } finally {
      this.running = false;
    }
  }

  private async reconcile(): Promise<void> {
    try {
      this.state = reconcile(this.state, await this.deps.fetchDetail());
    } catch {
      return; // history is unreachable: keep what is shown; the next reconnect tries again
    }
    this.deps.onChange(this.state, this.status, null);
  }

  private async connect(
    signal: AbortSignal,
    onHealthy: () => void,
  ): Promise<"ended" | "reconnect" | "dropped" | "unauthorized" | "forbidden" | "bad"> {
    const response = await this.deps.openStream(this.state.maxSeq, signal);
    if (response.status === 401) return "unauthorized";
    if (response.status === 403 || response.status === 404) return "forbidden";
    if (!response.ok || response.body === null) return "bad";
    this.opens += 1;
    this.emit("live");
    if (this.opens > 1) await this.reconcile(); // after every reconnect

    // Mutated from the parser callback, so kept in an object the compiler does not narrow.
    const progress: { outcome: "ended" | "reconnect" | null; needsReconcile: boolean } = {
      outcome: null,
      needsReconcile: false,
    };
    const parser = parseSse((frame) => {
      if (frame.event === "end") {
        progress.outcome = endWantsReconnect(frame.data) ? "reconnect" : "ended";
        return;
      }
      let raw: unknown;
      try {
        raw = JSON.parse(frame.data);
      } catch {
        raw = null;
      }
      const event = parseEvent(raw);
      if (event === null) {
        this.droppedFrames += 1;
        progress.needsReconcile = true;
        return;
      }
      if (event.execution_id !== this.state.execution.id) return;
      this.state = applyEvents(this.state, [event]);
    });

    const reader = response.body.getReader();
    const decoder = new TextDecoder();
    const onAbort = () => {
      void reader.cancel().catch(() => undefined);
    };
    signal.addEventListener("abort", onAbort, { once: true });
    try {
      for (;;) {
        const { done, value } = await reader.read();
        if (done) break;
        onHealthy();
        parser.push(decoder.decode(value, { stream: true }));
        this.deps.onChange(this.state, this.status, null);
        if (progress.outcome !== null) break;
      }
    } finally {
      signal.removeEventListener("abort", onAbort);
      void reader.cancel().catch(() => undefined);
    }
    if (progress.needsReconcile) await this.reconcile();
    if (signal.aborted) throw new Interrupted();
    return progress.outcome ?? "dropped"; // closed without an end frame: a drop
  }
}
