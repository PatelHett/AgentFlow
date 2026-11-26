import { render, screen, within } from "@testing-library/react";
import { useState } from "react";
import { describe, expect, it } from "vitest";

import { at, detail, rawStep } from "../model/fixtures";
import { buildRows, createTimeline } from "../model/timeline";

import { Timeline } from "./Timeline";

const NOW = Date.parse(at(100));
const LOOP_ID = "11111111-1111-4111-8111-111111111111";

function Harness({
  steps,
  initiallyExpanded = [],
}: {
  steps: Record<string, unknown>[];
  initiallyExpanded?: string[];
}) {
  const [expanded, setExpanded] = useState(new Set(initiallyExpanded));
  const rows = buildRows(createTimeline(detail(steps)), { expanded, now: NOW });
  return (
    <Timeline
      rows={rows}
      now={NOW}
      selectedKey={null}
      lastUpdated={null}
      onOpen={() => undefined}
      onToggle={(key) => {
        setExpanded((prev) => {
          const next = new Set(prev);
          if (!next.delete(key)) next.add(key);
          return next;
        });
      }}
    />
  );
}

const structured = [
  rawStep({ node_id: "pick", branch: "big" }),
  rawStep({
    node_id: "unchosen",
    status: "SKIPPED",
    skip_reason: "branch_not_taken",
    started_at: null,
    finished_at: null,
  }),
  rawStep({
    node_id: "merge",
    join: {
      policy: "any",
      inputs: [
        { node_id: "a", status: "completed" },
        { node_id: "b", status: "failed" },
      ],
    },
  }),
  rawStep({ id: LOOP_ID, node_id: "loop", for_each: { count: 3, failed: 1 } }),
  ...[0, 1, 2].map((i) =>
    rawStep({
      node_id: `loop[${String(i)}]/b1`,
      parent_step_id: LOOP_ID,
      iteration_index: i,
      iteration_total: 3,
      status: i === 1 ? "FAILED" : "COMPLETED",
      failure_reason: i === 1 ? "item failed" : null,
    }),
  ),
];

describe("Timeline structure (ADR-024)", () => {
  it("shows the chosen Branch path, the Join policy with each path, and a humanized skip reason", () => {
    render(<Harness steps={structured} />);

    const row = (name: string) => screen.getByRole("row", { name: new RegExp(name) });
    expect(within(row("pick")).getByText("took big")).toBeInTheDocument();
    expect(within(row("unchosen")).getByText("branch not taken")).toBeInTheDocument();
    expect(within(row("merge")).getByText("join any: a completed, b failed")).toBeInTheDocument();
  });

  it("nests the iterations under the For-Each in index order and counts failures", () => {
    render(<Harness steps={structured} initiallyExpanded={["node:loop"]} />);

    const rows = screen.getAllByRole("row").map((r) => r.textContent ?? "");
    const loop = rows.findIndex((t) => t.includes("loop") && !t.includes("loop["));
    const body = rows.flatMap((t, i) => (t.includes("loop[") ? [i] : []));
    expect(body).toHaveLength(3);
    expect(body.every((i) => i > loop)).toBe(true);
    expect(rows[body[0] ?? 0]).toContain("item 1 of 3");
    expect(rows[body[2] ?? 0]).toContain("item 3 of 3");
    expect(rows[loop]).toContain("3 of 3 items: 2 completed, 1 failed");
  });
});
