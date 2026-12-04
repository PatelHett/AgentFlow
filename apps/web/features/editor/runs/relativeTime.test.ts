import { describe, expect, it } from "vitest";

import { relativeTime } from "./relativeTime";

const NOW = Date.UTC(2030, 0, 1, 12, 0, 0);
const ago = (seconds: number) => new Date(NOW - seconds * 1000).toISOString();

describe("relativeTime", () => {
  it.each([
    [5, "just now"],
    [90, "1 min ago"],
    [60 * 59, "59 min ago"],
    [60 * 60 * 3, "3 h ago"],
    [60 * 60 * 24 * 2, "2 d ago"],
  ])("%i seconds ago reads %s", (seconds, text) => {
    expect(relativeTime(ago(seconds), NOW)).toBe(text);
  });

  it("is empty for a missing or invalid time", () => {
    expect(relativeTime(null, NOW)).toBe("");
    expect(relativeTime("not a date", NOW)).toBe("");
  });
});
