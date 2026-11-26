import { describe, expect, it } from "vitest";

import { at, detail, executionEvent, logEvent, rawStep, stepEvent } from "./fixtures";
import {
  applyEvents,
  buildRows,
  createTimeline,
  reconcile,
  stepsOf,
  type TimelineRow,
} from "./timeline";

const NOW = Date.parse(at(100));
const rows = (state: ReturnType<typeof createTimeline>, expanded: string[] = []): TimelineRow[] =>
  buildRows(state, { expanded: new Set(expanded), now: NOW });
const summary = (state: ReturnType<typeof createTimeline>) =>
  stepsOf(state).map((s) => [s.node_id, s.attempt, s.status, s.started_at, s.finished_at]);

const SCRIPT = [
  executionEvent(3, "RUNNING", 0),
  stepEvent(5, "a", "RUNNING", 0),
  stepEvent(9, "a", "COMPLETED", 2),
  stepEvent(12, "b", "RUNNING", 2),
  stepEvent(15, "b", "FAILED", 4, { error: { message: "boom" } }),
  stepEvent(21, "c", "SKIPPED", 4, { skip_reason: "branch not taken" }),
  logEvent(22, "hello", "b"),
];

describe("timeline state", () => {
  it("events delivered out of order, duplicated and with gaps give the ordered result", () => {
    const ordered = applyEvents(createTimeline(detail()), SCRIPT);
    const shuffled = [
      SCRIPT[4],
      SCRIPT[1],
      SCRIPT[1],
      SCRIPT[6],
      SCRIPT[3],
      SCRIPT[0],
      SCRIPT[5],
      SCRIPT[2],
      SCRIPT[4],
    ];
    let state = createTimeline(detail());
    for (const event of shuffled) state = applyEvents(state, event ? [event] : []);

    expect(summary(state)).toEqual(summary(ordered));
    expect(summary(state)).toEqual([
      ["a", 1, "COMPLETED", at(0), at(2)],
      ["b", 1, "FAILED", at(2), at(4)],
      ["c", 1, "SKIPPED", null, null],
    ]);
    expect(state.execution.status).toBe("RUNNING");
    expect(state.logs.map((l) => l.seq)).toEqual([22]);
    expect(state.maxSeq).toBe(22);
  });

  it("a late lower seq is inserted in order and never undoes a newer status", () => {
    let state = createTimeline(detail());
    state = applyEvents(state, [stepEvent(9, "a", "COMPLETED", 2)]);
    state = applyEvents(state, [stepEvent(5, "a", "RUNNING", 0)]);

    expect(stepsOf(state)[0]?.status).toBe("COMPLETED");
  });

  it("reconciling merges the authoritative summary with what the stream delivered", () => {
    let state = createTimeline(detail());
    state = applyEvents(state, [stepEvent(5, "a", "RUNNING", 0)]);
    const authoritative = detail(
      [
        rawStep({ node_id: "a", status: "COMPLETED", started_at: at(0), finished_at: at(2) }),
        rawStep({ node_id: "b", status: "RUNNING", finished_at: null, duration_ms: null }),
      ],
      { last_event_seq: 12 },
    );

    const merged = reconcile(state, authoritative);

    expect(stepsOf(merged).map((s) => [s.node_id, s.status])).toEqual([
      ["a", "COMPLETED"],
      ["b", "RUNNING"],
    ]);
    expect(merged.recovered).toBe(true);
    // and an event the snapshot already reflects cannot take a Step backwards
    const later = applyEvents(merged, [stepEvent(5, "a", "RUNNING", 0)]);
    expect(stepsOf(later)[0]?.status).toBe("COMPLETED");
  });

  it("an unknown status renders as Unknown and does not break the rows", () => {
    const state = createTimeline(detail([rawStep({ node_id: "x", status: "TELEPORTING" })]));

    const [row] = rows(state);

    expect(row?.step.status).toBe("UNKNOWN");
    expect(row?.step.rawStatus).toBe("TELEPORTING");
  });

  it("a Step with retries shows its attempt count and one sub-row per attempt when expanded", () => {
    const state = createTimeline(
      detail([
        rawStep({
          node_id: "fetch",
          attempt: 1,
          status: "FAILED",
          failure_reason: "e1",
          error: { message: "e1" },
        }),
        rawStep({
          node_id: "fetch",
          attempt: 2,
          status: "FAILED",
          failure_reason: "e2",
          error: { message: "e2" },
        }),
        rawStep({
          node_id: "fetch",
          attempt: 3,
          status: "FAILED",
          failure_reason: "e3",
          error: { message: "e3" },
        }),
      ]),
    );

    const collapsed = rows(state);
    const expanded = rows(state, ["node:fetch"]);

    expect(collapsed).toHaveLength(1);
    expect(collapsed[0]?.attemptCount).toBe(3);
    expect(collapsed[0]?.step.attempt).toBe(3);
    expect(expanded.map((r) => [r.kind, r.step.attempt, r.step.failure_reason])).toEqual([
      ["node", 3, "e3"],
      ["attempt", 1, "e1"],
      ["attempt", 2, "e2"],
      ["attempt", 3, "e3"],
    ]);
  });

  it("waiting-for-approval and skipped Steps keep their own state and reason", () => {
    const state = createTimeline(
      detail([
        rawStep({
          node_id: "ask",
          status: "WAITING_APPROVAL",
          finished_at: null,
          duration_ms: null,
        }),
        rawStep({
          node_id: "other",
          status: "SKIPPED",
          skip_reason: "branch not taken",
          started_at: null,
          finished_at: null,
          duration_ms: null,
        }),
      ]),
    );

    const [waiting, skipped] = rows(state);

    expect(waiting?.step.status).toBe("WAITING_APPROVAL");
    expect(skipped?.step.status).toBe("SKIPPED");
    expect(skipped?.step.skip_reason).toBe("branch not taken");
  });

  it("nested Steps and iterations (ADR-024 shape) group under their parent in index order", () => {
    const parent = rawStep({ node_id: "loop", status: "RUNNING", finished_at: null });
    // 20 iterations that completed out of order (a fixed shuffle of 0..19)
    const completionOrder = [7, 19, 3, 12, 0, 15, 9, 1, 18, 5, 11, 2, 16, 8, 13, 4, 17, 6, 10, 14];
    const iterations = completionOrder.map((index) =>
      rawStep({
        node_id: `body[${String(index)}]`,
        parent_step_id: parent["id"],
        iteration_index: index,
        iteration_total: 20,
      }),
    );
    const state = createTimeline(detail([parent, ...iterations]));

    const collapsed = rows(state);
    const open = rows(state, ["node:loop"]);

    expect(collapsed).toHaveLength(1);
    expect(collapsed[0]?.childCount).toBe(20);
    expect(collapsed[0]?.childStats?.completed).toBe(20);
    expect(open.slice(1).map((r) => r.step.iteration_index)).toEqual(
      Array.from({ length: 20 }, (_, i) => i),
    );
    expect(open[1]?.depth).toBe(1);
  });

  it("Steps whose time spans overlap are marked as one parallel group", () => {
    const state = createTimeline(
      detail([
        rawStep({ node_id: "p1", started_at: at(0), finished_at: at(5) }),
        rawStep({ node_id: "p2", started_at: at(1), finished_at: at(4) }),
        rawStep({ node_id: "after", started_at: at(6), finished_at: at(7) }),
      ]),
    );

    const [p1, p2, after] = rows(state);

    expect(p1?.parallelGroup).not.toBeNull();
    expect(p1?.parallelGroup).toBe(p2?.parallelGroup);
    expect(after?.parallelGroup).toBeNull();
  });
});
