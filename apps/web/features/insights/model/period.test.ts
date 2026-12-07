import { describe, expect, it } from "vitest";

import { DEFAULT_STATE, parseState, resolveRange, stateToQuery } from "./period";

const WF = "33333333-3333-4333-8333-333333333333";
const NOW = new Date(2030, 0, 10, 15, 30);

describe("dashboard URL state", () => {
  it("reads the period, range, workflow and tab", () => {
    expect(
      parseState(
        new URLSearchParams(
          `period=custom&from=2030-01-01&to=2030-01-05&workflow=${WF}&tab=failures`,
        ),
      ),
    ).toEqual({
      period: "custom",
      from: "2030-01-01",
      to: "2030-01-05",
      workflowId: WF,
      tab: "failures",
    });
  });

  it("falls back to the defaults for anything it does not understand", () => {
    expect(parseState(new URLSearchParams("period=1y&from=x&workflow=nope&tab=secret"))).toEqual(
      DEFAULT_STATE,
    );
  });

  it("writes only what differs from the defaults", () => {
    expect(stateToQuery(DEFAULT_STATE)).toBe("");
    expect(stateToQuery({ ...DEFAULT_STATE, period: "30d", tab: "steps" })).toBe(
      "period=30d&tab=steps",
    );
    expect(
      stateToQuery({ ...DEFAULT_STATE, period: "custom", from: "2030-01-01", to: "2030-01-02" }),
    ).toBe("period=custom&from=2030-01-01&to=2030-01-02");
  });

  it("keeps a custom range out of the URL unless the period is custom", () => {
    expect(stateToQuery({ ...DEFAULT_STATE, from: "2030-01-01", to: "2030-01-02" })).toBe("");
  });
});

describe("resolveRange", () => {
  it("today runs from local midnight to now", () => {
    expect(resolveRange({ ...DEFAULT_STATE, period: "today" }, NOW)).toEqual({
      from: new Date(2030, 0, 10).toISOString(),
      to: NOW.toISOString(),
    });
  });

  it("7, 30 and 90 days end now", () => {
    for (const [period, days] of [
      ["7d", 7],
      ["30d", 30],
      ["90d", 90],
    ] as const) {
      const range = resolveRange({ ...DEFAULT_STATE, period }, NOW);
      expect(range).not.toBeNull();
      expect(new Date(NOW).getTime() - new Date(range?.from ?? "").getTime()).toBe(
        days * 86_400_000,
      );
    }
  });

  it("a custom range covers whole days, both ends included", () => {
    expect(
      resolveRange(
        { ...DEFAULT_STATE, period: "custom", from: "2030-01-01", to: "2030-01-03" },
        NOW,
      ),
    ).toEqual({
      from: new Date(2030, 0, 1).toISOString(),
      to: new Date(2030, 0, 4).toISOString(),
    });
  });

  it("an incomplete, reversed or too long custom range is not sent", () => {
    const custom = { ...DEFAULT_STATE, period: "custom" as const };
    expect(resolveRange({ ...custom, from: "2030-01-01" }, NOW)).toBeNull();
    expect(resolveRange({ ...custom, from: "2030-01-05", to: "2030-01-01" }, NOW)).toBeNull();
    expect(resolveRange({ ...custom, from: "2028-01-01", to: "2030-01-01" }, NOW)).toBeNull();
  });
});
