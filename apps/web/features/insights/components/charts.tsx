"use client";

/**
 * Plain CSS/SVG charts (no chart library). Every chart names itself, names each mark with its
 * exact values for screen readers and keyboard users, shows them in a tooltip on hover or focus,
 * and says so when the period has no data. Colours are Tailwind classes with `dark:` variants.
 */
import { useState, type ReactNode } from "react";

import { cn } from "@/lib/utils";

import { formatPercent } from "../model/format";

export const NO_DATA = "No data for this period";

export function NoData({ className }: { className?: string }) {
  return (
    <p
      className={cn(
        "flex h-full min-h-24 items-center justify-center rounded-lg border border-dashed text-sm text-muted-foreground",
        className,
      )}
    >
      {NO_DATA}
    </p>
  );
}

function Tooltip({ at, children }: { at: number; children: ReactNode }) {
  // ``at`` is the mark's horizontal centre in percent; keep the box inside the chart.
  const left = Math.min(Math.max(at, 12), 88);
  return (
    <div
      role="tooltip"
      style={{ left: `${String(left)}%` }}
      className="pointer-events-none absolute top-0 z-10 -translate-x-1/2 -translate-y-full whitespace-nowrap rounded-md border bg-card px-2.5 py-1.5 text-xs text-foreground shadow-md"
    >
      {children}
    </div>
  );
}

function useActive() {
  const [active, setActive] = useState<number | null>(null);
  const bind = (index: number) => ({
    tabIndex: 0,
    onMouseEnter: () => {
      setActive(index);
    },
    onMouseLeave: () => {
      setActive(null);
    },
    onFocus: () => {
      setActive(index);
    },
    onBlur: () => {
      setActive(null);
    },
  });
  return { active, bind };
}

function AxisLabels({ labels }: { labels: string[] }) {
  if (labels.length === 0) return null;
  const middle = labels.length > 2 ? labels[Math.floor(labels.length / 2)] : undefined;
  return (
    <div
      aria-hidden="true"
      className="mt-1.5 flex justify-between text-[11px] text-muted-foreground"
    >
      <span>{labels[0]}</span>
      {middle !== undefined && <span>{middle}</span>}
      {labels.length > 1 && <span>{labels[labels.length - 1]}</span>}
    </div>
  );
}

export interface Segment<K extends string> {
  key: K;
  label: string;
  /** Background colour classes of the segment (with a `dark:` variant). */
  className: string;
}

/** Vertical bars, one per bucket, each stacked by ``segments``. */
export function StackedBars<K extends string>({
  title,
  labels,
  segments,
  rows,
  format = (n: number) => n.toLocaleString("en-US"),
  height = "h-44",
}: {
  title: string;
  labels: string[];
  segments: readonly Segment<K>[];
  rows: readonly Record<K, number>[];
  format?: (n: number) => string;
  height?: string;
}) {
  const { active, bind } = useActive();
  const totals = rows.map((row) => segments.reduce((sum, s) => sum + row[s.key], 0));
  const max = Math.max(0, ...totals);
  if (max === 0) return <NoData className={height} />;
  const describe = (i: number) =>
    `${labels[i] ?? ""}: ${segments.map((s) => `${s.label} ${format(rows[i]?.[s.key] ?? 0)}`).join(", ")}`;

  return (
    <div>
      <Legend segments={segments} />
      <div className="relative">
        <span
          aria-hidden="true"
          className="absolute -top-1 left-0 text-[11px] text-muted-foreground"
        >
          {format(max)}
        </span>
        <ul
          aria-label={title}
          className={cn(
            "flex items-end gap-px border-b pt-4",
            rows.length > 60 ? "gap-0" : "gap-0.5",
            height,
          )}
        >
          {rows.map((row, i) => (
            <li
              key={labels[i] ?? i}
              aria-label={describe(i)}
              {...bind(i)}
              className="group flex h-full flex-1 cursor-default flex-col justify-end rounded-sm outline-none focus-visible:ring-2 focus-visible:ring-ring"
            >
              <div
                className="flex w-full flex-col-reverse overflow-hidden rounded-t-sm group-hover:opacity-80"
                style={{ height: `${String(((totals[i] ?? 0) / max) * 100)}%` }}
              >
                {segments.map((s) =>
                  row[s.key] > 0 ? (
                    <div
                      key={s.key}
                      className={s.className}
                      style={{ height: `${String((row[s.key] / (totals[i] || 1)) * 100)}%` }}
                    />
                  ) : null,
                )}
              </div>
            </li>
          ))}
        </ul>
        {active !== null && (
          <Tooltip at={((active + 0.5) / rows.length) * 100}>
            <p className="font-medium">{labels[active]}</p>
            {segments.map((s) => (
              <p key={s.key} className="flex items-center justify-between gap-3">
                <span className="flex items-center gap-1.5">
                  <span aria-hidden="true" className={cn("size-2 rounded-sm", s.className)} />
                  <span>{s.label}</span>
                </span>
                <span className="tabular-nums">{format(rows[active]?.[s.key] ?? 0)}</span>
              </p>
            ))}
          </Tooltip>
        )}
      </div>
      <AxisLabels labels={labels} />
    </div>
  );
}

export function Legend<K extends string>({ segments }: { segments: readonly Segment<K>[] }) {
  return (
    <ul aria-hidden="true" className="mb-2 flex flex-wrap gap-3 text-xs text-muted-foreground">
      {segments.map((s) => (
        <li key={s.key} className="flex items-center gap-1.5">
          <span className={cn("size-2.5 rounded-sm", s.className)} />
          {s.label}
        </li>
      ))}
    </ul>
  );
}

/** A line with a soft area under it, one point per bucket. */
export function LineChart({
  title,
  labels,
  values,
  format,
  height = "h-36",
}: {
  title: string;
  labels: string[];
  values: number[];
  format: (n: number) => string;
  height?: string;
}) {
  const { active, bind } = useActive();
  const max = Math.max(0, ...values);
  if (max === 0) return <NoData className={height} />;
  const n = values.length;
  const x = (i: number) => (n === 1 ? 50 : (i / (n - 1)) * 100);
  const y = (v: number) => 38 - (v / max) * 36;
  const line = values.map((v, i) => `${x(i).toFixed(2)},${y(v).toFixed(2)}`).join(" ");
  const area = `M0,40 L${values.map((v, i) => `${x(i).toFixed(2)},${y(v).toFixed(2)}`).join(" L")} L100,40 Z`;

  return (
    <figure aria-label={title} className="m-0">
      <div className={cn("relative", height)}>
        <span
          aria-hidden="true"
          className="absolute -top-1 left-0 text-[11px] text-muted-foreground"
        >
          {format(max)}
        </span>
        <svg
          aria-hidden="true"
          viewBox="0 0 100 40"
          preserveAspectRatio="none"
          className="absolute inset-0 size-full overflow-visible pt-4"
        >
          <path d={area} className="fill-indigo-500/15 dark:fill-indigo-400/20" />
          <polyline
            points={line}
            fill="none"
            vectorEffect="non-scaling-stroke"
            strokeWidth={2}
            className="stroke-indigo-600 dark:stroke-indigo-400"
          />
          {active !== null && (
            <line
              x1={x(active)}
              x2={x(active)}
              y1={0}
              y2={40}
              vectorEffect="non-scaling-stroke"
              className="stroke-muted-foreground/50"
              strokeDasharray="2 2"
            />
          )}
        </svg>
        <ul className="absolute inset-0 flex">
          {values.map((v, i) => (
            <li
              key={labels[i] ?? i}
              aria-label={`${labels[i] ?? ""}: ${format(v)}`}
              {...bind(i)}
              className="h-full flex-1 outline-none focus-visible:ring-2 focus-visible:ring-ring"
            />
          ))}
        </ul>
        {active !== null && (
          <Tooltip at={x(active)}>
            {labels[active]}: <span className="tabular-nums">{format(values[active] ?? 0)}</span>
          </Tooltip>
        )}
      </div>
      <AxisLabels labels={labels} />
    </figure>
  );
}

/** A tiny trend line for a table row. */
export function Sparkline({ label, values }: { label: string; values: number[] }) {
  const max = Math.max(1, ...values);
  const n = values.length;
  const points = values
    .map(
      (v, i) =>
        `${(n <= 1 ? 40 : (i / (n - 1)) * 80).toFixed(1)},${(22 - (v / max) * 20).toFixed(1)}`,
    )
    .join(" ");
  return (
    <svg
      role="img"
      aria-label={`${label}: ${values.join(", ")}`}
      viewBox="0 0 80 24"
      className="h-6 w-20 overflow-visible"
    >
      <title>{`${label}: ${values.join(", ")}`}</title>
      <polyline
        points={points}
        fill="none"
        strokeWidth={1.5}
        strokeLinejoin="round"
        className="stroke-indigo-600 dark:stroke-indigo-400"
      />
    </svg>
  );
}

/** Horizontal bars of each item's share of the whole. */
export function ShareBars({
  title,
  items,
  format,
}: {
  title: string;
  items: { label: string; value: number }[];
  format: (n: number) => string;
}) {
  const total = items.reduce((sum, i) => sum + i.value, 0);
  if (total <= 0) return <NoData />;
  return (
    <ul aria-label={title} className="space-y-2.5">
      {items.map((item) => {
        const share = item.value / total;
        return (
          <li key={item.label} className="space-y-1" title={`${item.label}: ${format(item.value)}`}>
            <div className="flex items-baseline justify-between gap-3 text-sm">
              <span className="min-w-0 truncate">{item.label}</span>
              <span className="shrink-0 tabular-nums text-muted-foreground">
                <span className="sr-only">{format(item.value)}, </span>
                {formatPercent(share)}
              </span>
            </div>
            <div aria-hidden="true" className="h-2 overflow-hidden rounded-full bg-muted">
              <div
                className="h-full rounded-full bg-indigo-500 dark:bg-indigo-400"
                style={{ width: `${String(share * 100)}%` }}
              />
            </div>
          </li>
        );
      })}
    </ul>
  );
}
