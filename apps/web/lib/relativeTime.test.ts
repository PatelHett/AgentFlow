import { describe, expect, it } from "vitest";

import { formatRelative } from "./relativeTime";

const NOW = new Date("2026-12-04T12:00:00Z");

describe("formatRelative", () => {
  it("says just now for under a minute", () => {
    expect(formatRelative("2026-12-04T11:59:30Z", NOW)).toBe("just now");
  });

  it("uses minutes, hours and days", () => {
    expect(formatRelative("2026-12-04T11:55:00Z", NOW)).toBe("5 minutes ago");
    expect(formatRelative("2026-12-04T09:00:00Z", NOW)).toBe("3 hours ago");
    expect(formatRelative("2026-12-03T12:00:00Z", NOW)).toBe("yesterday");
    expect(formatRelative("2026-11-29T12:00:00Z", NOW)).toBe("5 days ago");
  });

  it("falls back to the date after a month, and to nothing for a bad value", () => {
    expect(formatRelative("2026-09-01T12:00:00Z", NOW)).toBe("2026-09-01");
    expect(formatRelative("not a date", NOW)).toBe("");
  });
});
