import { fireEvent, render, screen, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { LineChart, ShareBars, Sparkline, StackedBars } from "./charts";

const SERIES = [
  { completed: 2, failed: 1, other: 0 },
  { completed: 0, failed: 0, other: 3 },
];
const LABELS = ["Mon 1", "Tue 2"];
const SEGMENTS = [
  { key: "completed", label: "Completed", className: "bg-emerald-500" },
  { key: "failed", label: "Failed", className: "bg-red-500" },
  { key: "other", label: "Other", className: "bg-slate-400" },
] as const;

describe("StackedBars", () => {
  it("names each bar with its exact values and shows them on hover", () => {
    render(
      <StackedBars title="Runs over time" labels={LABELS} segments={SEGMENTS} rows={SERIES} />,
    );

    const chart = screen.getByRole("list", { name: "Runs over time" });
    const bars = within(chart).getAllByRole("listitem");
    expect(bars).toHaveLength(2);
    expect(bars[0]).toHaveAccessibleName("Mon 1: Completed 2, Failed 1, Other 0");

    fireEvent.mouseEnter(bars[1] as HTMLElement);
    const tip = screen.getByRole("tooltip");
    expect(tip).toHaveTextContent("Tue 2");
    expect(tip).toHaveTextContent("Other3");
  });

  it("says when the period has no data", () => {
    render(
      <StackedBars
        title="Runs over time"
        labels={LABELS}
        segments={SEGMENTS}
        rows={[
          { completed: 0, failed: 0, other: 0 },
          { completed: 0, failed: 0, other: 0 },
        ]}
      />,
    );
    expect(screen.getByText("No data for this period")).toBeInTheDocument();
    expect(screen.queryByRole("list")).toBeNull();
  });
});

describe("LineChart", () => {
  it("draws a line, names the chart and shows a point's value on hover", () => {
    render(
      <LineChart title="Tokens over time" labels={LABELS} values={[10, 30]} format={String} />,
    );

    const figure = screen.getByRole("figure", { name: "Tokens over time" });
    const points = within(figure).getAllByRole("listitem");
    expect(points[1]).toHaveAccessibleName("Tue 2: 30");
    fireEvent.focus(points[1] as HTMLElement);
    expect(screen.getByRole("tooltip")).toHaveTextContent("Tue 2: 30");
  });

  it("says when there is nothing to draw", () => {
    render(<LineChart title="Cost" labels={LABELS} values={[0, 0]} format={String} />);
    expect(screen.getByText("No data for this period")).toBeInTheDocument();
  });
});

describe("Sparkline", () => {
  it("is an image named with every value", () => {
    render(<Sparkline label="Runs per day" values={[0, 2, 1]} />);
    expect(screen.getByRole("img", { name: "Runs per day: 0, 2, 1" })).toBeInTheDocument();
  });
});

describe("ShareBars", () => {
  it("shows each item's share of the whole", () => {
    render(
      <ShareBars
        title="Runs by trigger"
        items={[
          { label: "manual", value: 3 },
          { label: "schedule", value: 1 },
        ]}
        format={String}
      />,
    );
    const list = screen.getByRole("list", { name: "Runs by trigger" });
    expect(within(list).getByText("manual")).toBeInTheDocument();
    expect(within(list).getByText("75%")).toBeInTheDocument();
    expect(within(list).getByText("25%")).toBeInTheDocument();
  });

  it("says when there is nothing to share", () => {
    render(<ShareBars title="Cost by model" items={[]} format={String} />);
    expect(screen.getByText("No data for this period")).toBeInTheDocument();
  });
});
