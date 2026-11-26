import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useState } from "react";
import { describe, expect, it, vi } from "vitest";

import { at, detail, rawStep } from "../model/fixtures";
import { buildRows, createTimeline } from "../model/timeline";

import { Timeline } from "./Timeline";

const NOW = Date.parse(at(100));

function Harness({
  steps,
  initiallyExpanded = [],
  onOpen = () => undefined,
  selectedKey = null,
}: {
  steps: Record<string, unknown>[];
  initiallyExpanded?: string[];
  onOpen?: (key: string) => void;
  selectedKey?: string | null;
}) {
  const [expanded, setExpanded] = useState(new Set(initiallyExpanded));
  const state = createTimeline(detail(steps));
  const rows = buildRows(state, { expanded, now: NOW });
  return (
    <Timeline
      rows={rows}
      now={NOW}
      selectedKey={selectedKey}
      lastUpdated={null}
      onOpen={(row) => {
        onOpen(row.key);
      }}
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

const many = (n: number) =>
  Array.from({ length: n }, (_, i) =>
    rawStep({
      node_id: `step-${String(i).padStart(4, "0")}`,
      started_at: at(i),
      finished_at: at(i + 1),
    }),
  );

describe("Timeline rows", () => {
  it("states every status as text, with the failure first line, the skip reason and attempts", () => {
    render(
      <Harness
        steps={[
          rawStep({ node_id: "ok" }),
          rawStep({
            node_id: "bad",
            status: "FAILED",
            failure_reason: "first line\nsecond line",
            error: { message: "x" },
          }),
          rawStep({
            node_id: "gone",
            status: "SKIPPED",
            skip_reason: "branch not taken",
            started_at: null,
            finished_at: null,
          }),
          rawStep({ node_id: "wait", status: "WAITING_APPROVAL", finished_at: null }),
          rawStep({ node_id: "live", status: "RUNNING", finished_at: null, started_at: at(90) }),
          rawStep({ node_id: "odd", status: "TELEPORTING" }),
          rawStep({ node_id: "retry", attempt: 1, status: "FAILED" }),
          rawStep({ node_id: "retry", attempt: 2, status: "FAILED" }),
          rawStep({ node_id: "retry", attempt: 3, status: "FAILED" }),
        ]}
      />,
    );

    const row = (name: string) => screen.getByRole("row", { name: new RegExp(name) });
    expect(within(row("ok")).getByText("Completed")).toBeInTheDocument();
    expect(within(row("bad")).getByText("Failed")).toBeInTheDocument();
    expect(within(row("bad")).getByText("first line")).toBeInTheDocument();
    expect(within(row("bad")).queryByText(/second line/)).toBeNull();
    expect(within(row("gone")).getByText("Skipped")).toBeInTheDocument();
    expect(within(row("gone")).getByText("branch not taken")).toBeInTheDocument();
    expect(within(row("wait")).getByText("Waiting for approval")).toBeInTheDocument();
    expect(within(row("live")).getByText("Running")).toBeInTheDocument();
    expect(within(row("live")).getByText("10 s")).toBeInTheDocument(); // live duration from started_at
    expect(within(row("odd")).getByText("Unknown")).toBeInTheDocument();
    expect(within(row("retry")).getByText("3 attempts")).toBeInTheDocument();
    expect(within(row("wait")).queryByRole("button")).toBeNull(); // nothing to act on
  });

  it("expanding a retried Step shows one sub-row per attempt, each with its own error", async () => {
    render(
      <Harness
        steps={[1, 2, 3].map((n) =>
          rawStep({
            node_id: "fetch",
            attempt: n,
            status: "FAILED",
            failure_reason: `error ${String(n)}`,
          }),
        )}
      />,
    );

    await userEvent.click(screen.getByRole("button", { name: /expand fetch/i }));

    const attempts = screen.getAllByRole("row").filter((r) => /Attempt \d/.test(r.textContent));
    expect(attempts.map((r) => r.textContent)).toEqual([
      expect.stringContaining("error 1"),
      expect.stringContaining("error 2"),
      expect.stringContaining("error 3"),
    ]);
  });

  it("marks a Step whose Tool call was recorded as would-have-called instead of showing a result", () => {
    render(
      <Harness
        steps={[rawStep({ node_id: "agent", tool_call_count: 1, would_have_called: true })]}
      />,
    );

    expect(screen.getByText("Would have called a Tool (not executed)")).toBeInTheDocument();
  });

  it("groups parallel Steps and summarises an iterating group", () => {
    const parent = rawStep({
      node_id: "loop",
      status: "RUNNING",
      started_at: at(20),
      finished_at: null,
    });
    const items = [0, 1, 2].map((i) =>
      rawStep({
        node_id: `body-${String(i)}`,
        parent_step_id: parent["id"],
        iteration_index: i,
        iteration_total: 3,
        status: i === 2 ? "RUNNING" : "COMPLETED",
        started_at: at(20 + i * 2),
        finished_at: i === 2 ? null : at(21 + i * 2),
      }),
    );
    render(
      <Harness
        steps={[
          rawStep({ node_id: "p1", started_at: at(0), finished_at: at(9) }),
          rawStep({ node_id: "p2", started_at: at(1), finished_at: at(5) }),
          parent,
          ...items,
        ]}
        initiallyExpanded={["node:loop"]}
      />,
    );

    expect(screen.getAllByText("parallel")).toHaveLength(2);
    expect(screen.getByText(/3 of 3 items: 2 completed, 0 failed, 1 running/)).toBeInTheDocument();
    const order = screen.getAllByRole("row").map((r) => /body-\d/.exec(r.textContent)?.[0]);
    expect(order.filter(Boolean)).toEqual(["body-0", "body-1", "body-2"]);
  });

  it("renders hostile node names as text", () => {
    const { container } = render(
      <Harness steps={[rawStep({ node_id: "<img src=x onerror=alert(1)>" })]} />,
    );

    expect(container.querySelector("img")).toBeNull();
    expect(screen.getByText("<img src=x onerror=alert(1)>")).toBeInTheDocument();
  });
});

describe("Timeline grid semantics and keyboard", () => {
  it("is a tree grid with levels, expansion state and a single tab stop", async () => {
    render(
      <Harness
        steps={[
          rawStep({ node_id: "loop" }),
          rawStep({ node_id: "child", parent_step_id: undefined }),
        ].map((s, i, all) => (i === 1 ? { ...s, parent_step_id: all[0]?.["id"] } : s))}
      />,
    );

    const grid = screen.getByRole("treegrid");
    const rows = within(grid).getAllByRole("row");
    expect(grid).toHaveAttribute("aria-rowcount", "1");
    expect(rows[0]).toHaveAttribute("aria-level", "1");
    expect(rows[0]).toHaveAttribute("aria-expanded", "false");
    expect(rows[0]).toHaveAttribute("aria-rowindex", "1");
    expect(rows.filter((r) => r.tabIndex === 0)).toHaveLength(1);

    rows[0]?.focus();
    await userEvent.keyboard("{ArrowRight}");
    const after = within(grid).getAllByRole("row");
    expect(after).toHaveLength(2);
    expect(after[0]).toHaveAttribute("aria-expanded", "true");
    expect(after[1]).toHaveAttribute("aria-level", "2");
    await userEvent.keyboard("{ArrowDown}");
    expect(after[1]).toHaveFocus();
    await userEvent.keyboard("{ArrowLeft}"); // a leaf moves to its parent
    expect(after[0]).toHaveFocus();
    await userEvent.keyboard("{ArrowLeft}"); // an expanded group collapses
    expect(within(grid).getAllByRole("row")).toHaveLength(1);
  });

  it("Enter opens the Step in the inspector and marks it selected", async () => {
    const onOpen = vi.fn();
    const { rerender } = render(
      <Harness steps={[rawStep({ node_id: "a" }), rawStep({ node_id: "b" })]} onOpen={onOpen} />,
    );

    screen.getAllByRole("row")[0]?.focus();
    await userEvent.keyboard("{ArrowDown}{Enter}");

    expect(onOpen).toHaveBeenCalledWith("node:b");
    rerender(
      <Harness
        steps={[rawStep({ node_id: "a" }), rawStep({ node_id: "b" })]}
        onOpen={onOpen}
        selectedKey="node:b"
      />,
    );
    expect(screen.getAllByRole("row")[1]).toHaveAttribute("aria-selected", "true");
  });

  it("above 200 rows only the visible rows plus overscan are in the DOM, aria-rowcount is the total and End reaches the last row", async () => {
    render(<Harness steps={many(1000)} />);

    const grid = screen.getByRole("treegrid");
    const rendered = within(grid).getAllByRole("row");
    expect(grid).toHaveAttribute("aria-rowcount", "1000");
    expect(rendered.length).toBeLessThan(60);
    expect(rendered.length).toBeGreaterThan(10);
    expect(rendered[0]).toHaveAttribute("aria-rowindex", "1");

    rendered[0]?.focus();
    await userEvent.keyboard("{End}");

    const last = within(grid).getAllByRole("row").at(-1);
    expect(last).toHaveAttribute("aria-rowindex", "1000");
    expect(last).toHaveFocus();
    expect(within(grid).getAllByRole("row").length).toBeLessThan(60);
  });

  it("renders every row up to 200", () => {
    render(<Harness steps={many(200)} />);
    expect(within(screen.getByRole("treegrid")).getAllByRole("row")).toHaveLength(200);
  });
});
