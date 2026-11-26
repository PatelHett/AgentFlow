import { describe, expect, it, vi } from "vitest";

import { at, detail, executionEvent, rawStep, stepEvent } from "./fixtures";
import { backoffDelay, LiveFollower, parseSse, shouldFollow, type LiveStatus } from "./live";
import type { ExecutionEvent } from "./schemas";
import { createTimeline, stepsOf } from "./timeline";

const enc = new TextEncoder();

function sseFrame(event: ExecutionEvent): string {
  const raw = {
    seq: event.seq,
    execution_id: event.execution_id,
    node_id: event.node_id,
    attempt: event.attempt,
    kind: event.kind,
    level: event.level,
    message: event.message,
    status: event.status,
    data: event.data,
    created_at: event.created_at,
  };
  return `id: ${String(event.seq)}\nevent: ${event.kind}\ndata: ${JSON.stringify(raw)}\n\n`;
}

/** A body that emits the chunks, then ends cleanly or (`drop`) errors like a cut connection. */
function body(chunks: string[], drop = false): ReadableStream<Uint8Array> {
  let i = 0;
  return new ReadableStream({
    pull(controller) {
      if (i < chunks.length) controller.enqueue(enc.encode(chunks[i++]));
      else if (drop) controller.error(new TypeError("network error"));
      else controller.close();
    },
  });
}

const END = 'event: end\ndata: {"status":"COMPLETED"}\n\n';

describe("SSE parsing", () => {
  it("assembles frames across chunk boundaries and ignores comments", () => {
    const frames: { id: string | null; event: string; data: string }[] = [];
    const parser = parseSse((f) => frames.push(f));

    parser.push(": keepalive\n\nid: 4\neve");
    parser.push('nt: log\ndata: {"a":');
    parser.push("1}\r\n\r\nevent: end\ndata: {}\n\n");

    expect(frames).toEqual([
      { id: "4", event: "log", data: '{"a":1}' },
      { id: null, event: "end", data: "{}" },
    ]);
  });
});

describe("backoff", () => {
  it("doubles from 1 s to 30 s with jitter", () => {
    const delays = [1, 2, 3, 4, 5, 6, 7].map((n) => backoffDelay(n, () => 0.5));
    expect(delays).toEqual([1000, 2000, 4000, 8000, 16000, 30000, 30000]);
    expect(backoffDelay(1, () => 0)).toBeLessThan(1000);
    expect(backoffDelay(1, () => 1)).toBeGreaterThan(1000);
  });
});

function setup(opts: { opens: (n: number, lastEventId: number) => Response | Promise<Response> }) {
  const opened: number[] = [];
  const statuses: LiveStatus[] = [];
  const sleeps: number[] = [];
  let latest = createTimeline(detail([], { last_event_seq: 2 }));
  const authoritative = detail(
    [
      rawStep({ node_id: "a", status: "COMPLETED", started_at: at(0), finished_at: at(2) }),
      rawStep({ node_id: "b", status: "COMPLETED", started_at: at(2), finished_at: at(3) }),
    ],
    { status: "COMPLETED", last_event_seq: 9 },
  );
  const fetchDetail = vi.fn(() => Promise.resolve(authoritative));
  const follower = new LiveFollower({
    openStream: (lastEventId) => {
      opened.push(lastEventId);
      return Promise.resolve(opts.opens(opened.length, lastEventId));
    },
    fetchDetail,
    sleep: (ms) => {
      sleeps.push(ms);
      return Promise.resolve();
    },
    random: () => 0.5,
    initial: latest,
    onChange: (state, status) => {
      latest = state;
      statuses.push(status);
    },
  });
  return { follower, opened, statuses, sleeps, fetchDetail, state: () => latest };
}

const ok = (b: ReadableStream<Uint8Array>) => new Response(b, { status: 200 });

describe("live following", () => {
  it("a terminal Execution never opens a stream", () => {
    expect(shouldFollow(detail([], { status: "COMPLETED" }).execution)).toBe(false);
    expect(shouldFollow(detail([], { status: "FAILED" }).execution)).toBe(false);
    expect(shouldFollow(detail([], { status: "CANCELLED" }).execution)).toBe(false);
    expect(shouldFollow(detail([], { status: "RUNNING" }).execution)).toBe(true);
    expect(shouldFollow(detail([], { status: "WAITING_APPROVAL" }).execution)).toBe(true);
  });

  it("a dropped stream reconnects from the last applied seq, applies nothing twice and ends equal to history", async () => {
    const first = [stepEvent(3, "a", "RUNNING", 0), stepEvent(4, "a", "COMPLETED", 2)];
    const second = [
      stepEvent(4, "a", "COMPLETED", 2), // redelivered after the cut: ignored
      stepEvent(7, "b", "RUNNING", 2), // a gap (5 and 6 are another stream's)
      stepEvent(9, "b", "COMPLETED", 3),
    ];
    const t = setup({
      opens: (n) =>
        n === 1 ? ok(body(first.map(sseFrame), true)) : ok(body([...second.map(sseFrame), END])),
    });

    await t.follower.start();

    expect(t.opened).toEqual([2, 4]); // resumed after the highest applied seq, and no token anywhere
    expect(t.statuses).toContain("interrupted");
    expect(t.statuses.at(-1)).toBe("ended");
    expect(stepsOf(t.state()).map((s) => [s.node_id, s.status])).toEqual([
      ["a", "COMPLETED"],
      ["b", "COMPLETED"],
    ]);
    expect(t.fetchDetail).toHaveBeenCalled(); // reconciled against history
    expect(t.sleeps).toEqual([1000]);
  });

  it("a server end with reconnect:true reconnects at once without counting as an error", async () => {
    const t = setup({
      opens: (n) =>
        n === 1
          ? ok(
              body([
                sseFrame(stepEvent(3, "a", "RUNNING", 0)),
                'event: end\ndata: {"reconnect":true}\n\n',
              ]),
            )
          : ok(body([END])),
    });

    await t.follower.start();

    expect(t.opened).toEqual([2, 3]);
    expect(t.sleeps).toEqual([]);
    expect(t.statuses).not.toContain("interrupted");
    expect(t.statuses.at(-1)).toBe("ended");
  });

  it("stops after 10 failed attempts and shows live updates paused, keeping the data", async () => {
    const t = setup({ opens: () => new Response("bad gateway", { status: 502 }) });

    await t.follower.start();

    expect(t.opened).toHaveLength(10);
    expect(t.statuses.at(-1)).toBe("paused");
    expect(t.sleeps).toHaveLength(9);
    // a manual retry starts over
    await t.follower.retry();
    expect(t.opened.length).toBeGreaterThan(10);
  });

  it("a 401 on open means the session is gone; 403 gets one silent retry then access is lost", async () => {
    const unauthorised = setup({ opens: () => new Response("", { status: 401 }) });
    await unauthorised.follower.start();
    expect(unauthorised.statuses.at(-1)).toBe("unauthorized");
    expect(unauthorised.opened).toHaveLength(1);

    const denied = setup({ opens: () => new Response("", { status: 403 }) });
    await denied.follower.start();
    expect(denied.opened).toHaveLength(2);
    expect(denied.statuses.at(-1)).toBe("denied");
  });

  it("a frame that fails parsing is dropped, counted, the stream stays open and a reconcile follows", async () => {
    const bad = 'id: 5\nevent: step.status\ndata: {"seq":"nope"}\n\n';
    const t = setup({
      opens: () => ok(body([bad, sseFrame(executionEvent(6, "RUNNING", 1)), END])),
    });

    await t.follower.start();

    expect(t.follower.droppedFrames).toBe(1);
    expect(t.opened).toHaveLength(1);
    expect(t.fetchDetail).toHaveBeenCalled();
    expect(t.state().execution.status).toBe("COMPLETED"); // from the authoritative reconcile
  });

  it("events for another Execution are ignored", async () => {
    const stranger = {
      ...stepEvent(3, "x", "RUNNING", 0),
      execution_id: "99999999-9999-4999-8999-999999999999",
    };
    const t = setup({ opens: () => ok(body([sseFrame(stranger), END])) });

    await t.follower.start();

    expect(stepsOf(t.state()).map((s) => s.node_id)).not.toContain("x");
  });

  it("never exposes a stream URL, token or query string in what it reports", async () => {
    const t = setup({ opens: () => new Response("", { status: 500 }) });
    await t.follower.start();
    expect(JSON.stringify(t.statuses)).not.toMatch(/token|\?/i);
  });
});
