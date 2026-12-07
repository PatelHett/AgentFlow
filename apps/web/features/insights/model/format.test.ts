import { describe, expect, it } from "vitest";

import { change, formatCost, formatMs, formatPercent, formatTokens } from "./format";

describe("dashboard formatting", () => {
  it("describes the change against the previous period", () => {
    expect(change(15, 10)).toEqual({ text: "▲ 50%", direction: "up" });
    expect(change(5, 10)).toEqual({ text: "▼ 50%", direction: "down" });
    expect(change(10, 10)).toEqual({ text: "0%", direction: "flat" });
    expect(change(3, 0)).toEqual({ text: "new", direction: "up" });
    expect(change(null, 4)).toEqual({ text: "–", direction: "flat" });
    expect(change(0, 0)).toEqual({ text: "–", direction: "flat" });
  });

  it("formats cost, tokens, rates and durations", () => {
    expect(formatCost("0.0123")).toBe("$0.0123");
    expect(formatCost("12.5")).toBe("$12.50");
    expect(formatCost("0")).toBe("$0.00");
    expect(formatTokens(1234567)).toBe("1,234,567");
    expect(formatPercent(0.5)).toBe("50%");
    expect(formatPercent(1 / 3)).toBe("33.3%");
    expect(formatPercent(null)).toBe("–");
    expect(formatMs(null)).toBe("–");
    expect(formatMs(2500)).toBe("2.5 s");
  });
});
