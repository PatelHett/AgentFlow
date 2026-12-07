import { describe, expect, it } from "vitest";

import { NO_FILTERS, filtersToApi, filtersToQuery, parseFilters } from "./filters";

const WF = "33333333-3333-4333-8333-333333333333";

describe("execution history filters", () => {
  it("reads every known filter from the query string", () => {
    const filters = parseFilters(
      new URLSearchParams(
        `status=FAILED&workflow=${WF}&trigger=schedule&from=2030-01-02&to=2030-01-05&q=quota`,
      ),
    );
    expect(filters).toEqual({
      status: "FAILED",
      workflowId: WF,
      trigger: "schedule",
      from: "2030-01-02",
      to: "2030-01-05",
      q: "quota",
    });
  });

  it("drops values it does not understand instead of sending them on", () => {
    const filters = parseFilters(
      new URLSearchParams("status=nope&workflow=x&trigger=fax&from=yesterday&to=2030-13-45"),
    );
    expect(filters).toEqual(NO_FILTERS);
  });

  it("writes only the filters that are set, so a shared link stays short", () => {
    expect(filtersToQuery(NO_FILTERS)).toBe("");
    expect(filtersToQuery({ ...NO_FILTERS, trigger: "webhook", q: "a b" })).toBe(
      "trigger=webhook&q=a+b",
    );
  });

  it("turns a date range into an inclusive start and an exclusive end of day", () => {
    const api = filtersToApi({ ...NO_FILTERS, from: "2030-01-02", to: "2030-01-05", q: " x " });
    expect(api).toEqual({
      createdFrom: new Date(2030, 0, 2).toISOString(),
      createdTo: new Date(2030, 0, 6).toISOString(),
      q: "x",
    });
  });
});
