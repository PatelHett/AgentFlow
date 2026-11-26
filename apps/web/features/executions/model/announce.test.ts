import { describe, expect, it } from "vitest";

import { describeChanges, statusCounts, ThrottledAnnouncer } from "./announce";
import { windowRows } from "./virtual";

describe("live announcements", () => {
  it("summarises status changes in one sentence", () => {
    const before = new Map([
      ["a", "RUNNING"],
      ["b", "RUNNING"],
      ["c", "RUNNING"],
    ]);
    const after = new Map([
      ["a", "COMPLETED"],
      ["b", "COMPLETED"],
      ["c", "FAILED"],
    ]);

    expect(describeChanges(statusCounts(before, after))).toBe("2 Steps completed, 1 failed");
    expect(describeChanges(statusCounts(after, after))).toBeNull();
    expect(describeChanges(statusCounts(new Map(), new Map([["a", "WAITING_APPROVAL"]])))).toBe(
      "1 Step waiting for approval",
    );
  });

  it("speaks at most once every 2 s and folds the withheld changes into the next sentence", () => {
    const spoken: string[] = [];
    const announcer = new ThrottledAnnouncer((sentence) => spoken.push(sentence), 2000);

    announcer.offer({ COMPLETED: 1 }, 0);
    announcer.offer({ COMPLETED: 1 }, 500);
    announcer.offer({ FAILED: 1 }, 1000);
    expect(spoken).toEqual(["1 Step completed"]);

    expect(announcer.flushDue(1999)).toBe(false);
    expect(announcer.flushDue(2000)).toBe(true);
    expect(spoken).toEqual(["1 Step completed", "1 Step completed, 1 failed"]);
  });
});

describe("virtual window", () => {
  it("renders every row up to the threshold, and only the visible rows plus overscan above it", () => {
    const small = windowRows({ total: 200, scrollTop: 0, viewport: 400, rowHeight: 40 });
    expect(small).toEqual({ start: 0, end: 200, virtual: false, padTop: 0, padBottom: 0 });

    const big = windowRows({ total: 1000, scrollTop: 4000, viewport: 400, rowHeight: 40 });
    expect(big.virtual).toBe(true);
    expect(big.start).toBe(100 - 20); // first visible row 100, overscan 20 above
    expect(big.end).toBe(110 + 20); // last visible row 109 (+1), overscan 20 below
    expect(big.padTop).toBe(80 * 40);
    expect(big.padBottom).toBe((1000 - 130) * 40);
  });

  it("clamps at both ends", () => {
    const top = windowRows({ total: 500, scrollTop: 0, viewport: 400, rowHeight: 40 });
    expect(top.start).toBe(0);
    const bottom = windowRows({ total: 500, scrollTop: 500 * 40, viewport: 400, rowHeight: 40 });
    expect(bottom.end).toBe(500);
  });
});
