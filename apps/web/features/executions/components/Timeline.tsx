"use client";

import { ChevronDown, ChevronRight } from "lucide-react";
import {
  forwardRef,
  useCallback,
  useEffect,
  useImperativeHandle,
  useMemo,
  useRef,
  useState,
  type KeyboardEvent,
} from "react";

import { escapeText } from "../model/payload";
import { skipLabel } from "../model/schemas";
import type { TimelineRow } from "../model/timeline";
import { windowRows } from "../model/virtual";

import { firstLine, formatDuration, formatTime } from "./format";
import { StatusLabel, statusLabel } from "./StatusLabel";

export const ROW_HEIGHT = 44;
const DEFAULT_VIEWPORT = 480;

export interface TimelineHandle {
  /** Move focus to the row with this key (used when the inspector is closed with Escape). */
  focusKey: (key: string) => void;
}

interface Props {
  rows: TimelineRow[];
  now: number;
  selectedKey: string | null;
  /** "hh:mm:ss" of the last update while live updates are interrupted, else null. */
  lastUpdated: string | null;
  onOpen: (row: TimelineRow) => void;
  onToggle: (key: string) => void;
}

function span(rows: TimelineRow[], now: number): { start: number; end: number } {
  let start = Infinity;
  let end = -Infinity;
  for (const { step } of rows) {
    if (step.started_at === null) continue;
    start = Math.min(start, Date.parse(step.started_at));
    end = Math.max(end, step.finished_at === null ? now : Date.parse(step.finished_at));
  }
  return Number.isFinite(start) ? { start, end: Math.max(end, start + 1) } : { start: 0, end: 1 };
}

function durationOf(row: TimelineRow, now: number): number | null {
  const { step } = row;
  if (step.status === "SKIPPED" || step.started_at === null) return null;
  if (step.status === "RUNNING" || step.status === "WAITING_APPROVAL") {
    return Math.max(0, now - Date.parse(step.started_at));
  }
  return step.duration_ms;
}

function Notes({ row }: { row: TimelineRow }) {
  const { step } = row;
  const notes: string[] = [];
  if (row.kind === "attempt")
    return step.failure_reason ? <span>{firstLine(escapeText(step.failure_reason))}</span> : null;
  if (step.status === "FAILED" && step.failure_reason)
    notes.push(firstLine(escapeText(step.failure_reason)));
  if (step.status === "SKIPPED" && step.skip_reason)
    notes.push(escapeText(skipLabel(step.skip_reason)));
  if (step.branch !== null) notes.push(`took ${escapeText(step.branch)}`);
  if (step.join !== null) {
    const paths = step.join.inputs.map((i) => `${escapeText(i.node_id)} ${escapeText(i.status)}`);
    notes.push(`join ${escapeText(step.join.policy)}: ${paths.join(", ")}`);
  }
  if (step.iteration_index !== null)
    notes.push(
      `item ${String(step.iteration_index + 1)}${step.iteration_total !== null ? ` of ${String(step.iteration_total)}` : ""}`,
    );
  if (step.for_each !== null && row.childStats === null)
    notes.push(
      `${String(step.for_each.count)} items${step.for_each.failed > 0 ? `, ${String(step.for_each.failed)} failed` : ""}`,
    );
  if (step.would_have_called) notes.push("Would have called a Tool (not executed)");
  if (row.attemptCount > 1) notes.push(`${String(row.attemptCount)} attempts`);
  if (row.parallelGroup !== null) notes.push("parallel");
  if (row.childStats !== null) {
    const s = row.childStats;
    const total = step.iteration_total ?? s.total;
    notes.push(
      `${String(s.total)} of ${String(Math.max(total, s.total))} items: ${String(s.completed)} completed, ${String(s.failed)} failed, ${String(s.running)} running`,
    );
    if (!row.expanded && row.worstStatus !== step.status)
      notes.push(`worst: ${statusLabel(row.worstStatus)}`);
  }
  return (
    <>
      {notes.map((note) => (
        <span key={note} className="mr-2 text-xs text-muted-foreground">
          {note}
        </span>
      ))}
    </>
  );
}

export const Timeline = forwardRef<TimelineHandle, Props>(function Timeline(
  { rows, now, selectedKey, lastUpdated, onOpen, onToggle },
  ref,
) {
  const container = useRef<HTMLDivElement>(null);
  const [scrollTop, setScrollTop] = useState(0);
  const [focusIndex, setFocusIndex] = useState(0);
  const [viewport, setViewport] = useState(DEFAULT_VIEWPORT);
  const focusPending = useRef(false);
  const axis = useMemo(() => span(rows, now), [rows, now]);
  const window = windowRows({ total: rows.length, scrollTop, viewport, rowHeight: ROW_HEIGHT });
  const active = Math.min(focusIndex, Math.max(0, rows.length - 1));

  const moveTo = useCallback(
    (index: number) => {
      const clamped = Math.max(0, Math.min(rows.length - 1, index));
      setFocusIndex(clamped);
      const top = clamped * ROW_HEIGHT;
      let next = scrollTop;
      if (top < scrollTop) next = top;
      else if (top + ROW_HEIGHT > scrollTop + viewport) next = top + ROW_HEIGHT - viewport;
      if (next !== scrollTop) {
        setScrollTop(next);
        if (container.current) container.current.scrollTop = next;
      }
      const rendered = container.current?.querySelector<HTMLElement>(
        `[data-row-index="${String(clamped)}"]`,
      );
      if (rendered) rendered.focus();
      else focusPending.current = true; // not rendered yet: the effect below focuses it
    },
    [rows.length, scrollTop, viewport],
  );

  useImperativeHandle(
    ref,
    () => ({
      focusKey(key: string) {
        const index = rows.findIndex((r) => r.key === key);
        if (index >= 0) moveTo(index);
      },
    }),
    [rows, moveTo],
  );

  // The viewport height follows the element (jsdom and first paint keep the default).
  useEffect(() => {
    const element = container.current;
    if (element === null || typeof ResizeObserver === "undefined") return;
    const observer = new ResizeObserver(() => {
      if (element.clientHeight > 0) setViewport(element.clientHeight);
    });
    observer.observe(element);
    return () => {
      observer.disconnect();
    };
  }, []);

  // After a keyboard move, once the target row is rendered, focus it (no state is set here).
  useEffect(() => {
    if (!focusPending.current) return;
    const target = container.current?.querySelector<HTMLElement>(
      `[data-row-index="${String(active)}"]`,
    );
    if (target) {
      focusPending.current = false;
      target.focus();
    }
  });

  const onKeyDown = (event: KeyboardEvent<HTMLDivElement>, index: number) => {
    const row = rows[index];
    if (row === undefined) return;
    switch (event.key) {
      case "ArrowDown":
        moveTo(index + 1);
        break;
      case "ArrowUp":
        moveTo(index - 1);
        break;
      case "Home":
        moveTo(0);
        break;
      case "End":
        moveTo(rows.length - 1);
        break;
      case "ArrowRight":
        if (row.expandable && !row.expanded) onToggle(row.key);
        else if (row.expanded) moveTo(index + 1);
        break;
      case "ArrowLeft":
        if (row.expanded) onToggle(row.key);
        else {
          for (let i = index - 1; i >= 0; i -= 1) {
            if ((rows[i] as TimelineRow).depth < row.depth) {
              moveTo(i);
              break;
            }
          }
        }
        break;
      case "Enter":
      case " ":
        onOpen(row);
        break;
      default:
        return; // Tab and everything else keep their default behaviour
    }
    event.preventDefault();
  };

  const visible = rows.slice(window.start, window.end);
  const span_ = axis.end - axis.start;

  return (
    <div
      ref={container}
      role="treegrid"
      aria-label="Execution timeline"
      aria-rowcount={rows.length}
      className="relative max-h-[30rem] overflow-auto rounded-md border"
      style={{ height: Math.min(rows.length, 11) * ROW_HEIGHT + 2 }}
      onScroll={(event) => {
        if (window.virtual) setScrollTop(event.currentTarget.scrollTop);
      }}
    >
      {window.padTop > 0 && <div role="presentation" style={{ height: window.padTop }} />}
      <div role="rowgroup">
        {visible.map((row, offset) => {
          const index = window.start + offset;
          const step = row.step;
          const duration = durationOf(row, now);
          const left =
            step.started_at === null
              ? 0
              : ((Date.parse(step.started_at) - axis.start) / span_) * 100;
          const end =
            step.started_at === null
              ? 0
              : (step.finished_at === null ? now : Date.parse(step.finished_at)) - axis.start;
          const width = Math.max(0.6, (end / span_) * 100 - left);
          const hollow = step.status === "SKIPPED";
          const showBar = step.started_at !== null && step.status !== "PENDING" && !hollow;
          return (
            <div
              key={row.key}
              role="row"
              data-row-index={index}
              aria-level={row.depth + 1}
              aria-rowindex={index + 1}
              {...(row.expandable ? { "aria-expanded": row.expanded } : {})}
              aria-selected={selectedKey === row.key}
              tabIndex={index === active ? 0 : -1}
              onFocus={() => {
                setFocusIndex(index);
              }}
              onClick={() => {
                setFocusIndex(index);
                onOpen(row);
              }}
              onKeyDown={(event) => {
                onKeyDown(event, index);
              }}
              style={{ height: ROW_HEIGHT, paddingLeft: 8 + row.depth * 20 }}
              className={`flex cursor-pointer items-center gap-3 border-b px-2 text-sm outline-none focus-visible:ring-2 focus-visible:ring-ring ${
                selectedKey === row.key ? "bg-accent" : "hover:bg-accent/50"
              } ${hollow || step.status === "PENDING" ? "text-muted-foreground" : ""}`}
            >
              <div role="gridcell" className="flex w-[22rem] min-w-0 items-center gap-2">
                {row.expandable ? (
                  <button
                    type="button"
                    tabIndex={-1}
                    aria-label={`${row.expanded ? "Collapse" : "Expand"} ${row.nodeId}`}
                    className="rounded p-0.5 hover:bg-accent"
                    onClick={(event) => {
                      event.stopPropagation();
                      onToggle(row.key);
                    }}
                  >
                    {row.expanded ? (
                      <ChevronDown aria-hidden="true" className="h-4 w-4" />
                    ) : (
                      <ChevronRight aria-hidden="true" className="h-4 w-4" />
                    )}
                  </button>
                ) : (
                  <span className="inline-block w-5" />
                )}
                <StatusLabel status={step.status} raw={step.rawStatus} />
                <span className="truncate font-medium">
                  {row.kind === "attempt"
                    ? `Attempt ${String(step.attempt)}`
                    : escapeText(row.nodeId)}
                </span>
              </div>
              <div role="gridcell" className="w-28 shrink-0 text-xs text-muted-foreground">
                {step.started_at !== null && <span>{formatTime(step.started_at)} </span>}
                {duration !== null && <span>{formatDuration(duration)}</span>}
                {lastUpdated !== null && step.status === "RUNNING" && (
                  <span className="block">last updated {lastUpdated}</span>
                )}
              </div>
              <div role="gridcell" className="min-w-0 flex-1 truncate">
                <Notes row={row} />
              </div>
              <div
                role="gridcell"
                aria-hidden="true"
                className="relative h-3 w-56 shrink-0 rounded bg-muted/40"
              >
                {showBar && (
                  <div
                    className={`absolute top-0 h-3 rounded ${
                      step.status === "FAILED"
                        ? "bg-red-600"
                        : step.status === "WAITING_APPROVAL"
                          ? "border border-dashed border-amber-600 bg-amber-200 dark:border-amber-400 dark:bg-amber-500/40"
                          : step.status === "RUNNING"
                            ? "bg-blue-600 motion-safe:animate-pulse"
                            : "bg-emerald-600"
                    }`}
                    style={{ left: `${String(left)}%`, width: `${String(width)}%` }}
                  />
                )}
                {hollow && <div className="absolute inset-x-0 top-1.5 border-t border-dashed" />}
              </div>
            </div>
          );
        })}
      </div>
      {window.padBottom > 0 && <div role="presentation" style={{ height: window.padBottom }} />}
    </div>
  );
});
