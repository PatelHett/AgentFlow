"use client";

import { useEffect, useRef, useState } from "react";

import { cn } from "@/lib/utils";

import { getStepDetail, getStepPayload } from "../api";
import { escapeText } from "../model/payload";
import type { StepDetail, StepInfo } from "../model/schemas";

import { ApprovalActions, type ApprovalsApi } from "./ApprovalActions";
import { formatDuration } from "./format";
import { ToolCallItem } from "./Inspector";
import { PayloadView } from "./PayloadView";
import { StatusLabel } from "./StatusLabel";

type Loaded = { key: string; state: "ready"; detail: StepDetail } | { key: string; state: "error" };

export interface StepCardProps {
  organizationId: string;
  executionId: string;
  step: StepInfo;
  /** Position in the run, shown as a number badge; omitted when the card stands alone. */
  index?: number;
  /** Highlighted as the node selected on the run graph. */
  selected?: boolean;
  /** Scroll the card into view and open its input when it becomes selected. */
  scrollIntoView?: boolean;
  /** Clicking the card selects its node on the graph. */
  onSelect?: (nodeId: string) => void;
  /** Shows a "Show on graph" button. */
  onShowOnGraph?: (nodeId: string) => void;
  /** Replaced in tests; defaults to the approvals API. */
  approvals?: ApprovalsApi;
  /** The node's name from the workflow; the card falls back to the node id. */
  label?: string;
}

/** One Step's status, tool calls, output and input. */
export function StepCard({
  organizationId,
  executionId,
  step,
  index,
  approvals,
  label,
  selected = false,
  scrollIntoView = false,
  onSelect,
  onShowOnGraph,
}: StepCardProps) {
  const stepId = step.id;
  const cardRef = useRef<HTMLLIElement>(null);
  const inputRef = useRef<HTMLDetailsElement>(null);

  useEffect(() => {
    if (!selected || !scrollIntoView) return;
    const card = cardRef.current;
    if (inputRef.current) inputRef.current.open = true;
    if (card && typeof card.scrollIntoView === "function") {
      card.scrollIntoView({ behavior: "smooth", block: "start" });
    }
  }, [selected, scrollIntoView]);

  // The status is part of the key so a Step that finishes while on screen loads its final output.
  const key = `${stepId ?? "-"}:${step.rawStatus}`;
  const [result, setResult] = useState<Loaded | null>(null);

  useEffect(() => {
    if (stepId === null) return;
    const guard = { cancelled: false };
    getStepDetail(organizationId, executionId, stepId).then(
      (detail) => {
        if (!guard.cancelled) setResult({ key, state: "ready", detail });
      },
      () => {
        if (!guard.cancelled) setResult({ key, state: "error" });
      },
    );
    return () => {
      guard.cancelled = true;
    };
  }, [organizationId, executionId, stepId, key]);

  const current = result?.key === key ? result : null;
  const detail = current?.state === "ready" ? current.detail : null;
  // Long text fields (an Agent's briefing, say) read better as text than as an escaped JSON string.
  const readable: [string, string][] =
    detail !== null && detail.output !== null && detail.output_preview === null
      ? Object.entries(detail.output).filter(
          (e): e is [string, string] =>
            typeof e[1] === "string" && (e[1].length > 80 || e[1].includes("\n")),
        )
      : [];
  const load = (kind: "input" | "output") => async () =>
    stepId === null ? null : (await getStepPayload(organizationId, executionId, stepId, kind)).data;

  return (
    <li
      ref={cardRef}
      aria-label={`Step ${escapeText(step.node_id)}`}
      aria-current={selected ? "true" : undefined}
      data-node-id={step.node_id}
      onClick={
        onSelect
          ? () => {
              onSelect(step.node_id);
            }
          : undefined
      }
      className={cn(
        "scroll-mt-4 space-y-3 rounded-lg border bg-card p-4 shadow-sm transition-shadow",
        selected && "ring-2 ring-ring",
      )}
    >
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
        {index !== undefined && (
          <span className="flex h-6 w-6 items-center justify-center rounded-full bg-muted text-xs font-medium">
            {String(index + 1)}
          </span>
        )}
        <h3 className="font-semibold">{escapeText(label ?? step.node_id)}</h3>
        {label !== undefined && label !== step.node_id && (
          <span className="font-mono text-xs text-muted-foreground">
            {escapeText(step.node_id)}
          </span>
        )}
        <StatusLabel status={step.status} raw={step.rawStatus} />
        <span className="text-xs text-muted-foreground">
          {step.duration_ms !== null && formatDuration(step.duration_ms)}
          {step.usage !== null && ` · ${String(step.usage.total_tokens)} tokens`}
          {step.model !== null && ` · ${escapeText(step.model)}`}
        </span>
        {onShowOnGraph && (
          <button
            type="button"
            aria-label={`Show ${escapeText(step.node_id)} on graph`}
            onClick={(event) => {
              event.stopPropagation();
              onShowOnGraph(step.node_id);
            }}
            className="ml-auto text-xs text-muted-foreground underline-offset-2 hover:text-foreground hover:underline"
          >
            Show on graph
          </button>
        )}
      </div>
      {step.failure_reason !== null && (
        <p className="text-sm text-red-700 dark:text-red-300">{escapeText(step.failure_reason)}</p>
      )}
      {step.status === "WAITING_APPROVAL" && (
        <ApprovalActions
          organizationId={organizationId}
          executionId={executionId}
          nodeId={step.node_id}
          {...(approvals ? { api: approvals } : {})}
        />
      )}
      {stepId === null && <p className="text-sm text-muted-foreground">Waiting for details…</p>}
      {stepId !== null && current === null && (
        <p className="text-sm text-muted-foreground">Loading…</p>
      )}
      {current?.state === "error" && (
        <p role="alert" className="text-sm text-destructive">
          The details of this Step could not be loaded
        </p>
      )}
      {detail !== null && (
        <>
          {detail.tool_calls.length > 0 && (
            <section className="space-y-1.5">
              <h4 className="text-sm font-medium">
                Tool calls ({String(detail.tool_calls.length)})
              </h4>
              <ul className="space-y-2">
                {detail.tool_calls.map((call, i) => (
                  <ToolCallItem key={`${call.name}-${String(i)}`} call={call} />
                ))}
              </ul>
            </section>
          )}
          <section className="space-y-1.5">
            <h4 className="text-sm font-medium">Output</h4>
            {readable.map(([name, text]) => (
              <div key={name} className="space-y-1">
                <p className="text-xs text-muted-foreground">{escapeText(name)}</p>
                <pre className="whitespace-pre-wrap break-words rounded-md bg-muted/50 p-3 font-sans text-sm leading-relaxed">
                  {text}
                </pre>
              </div>
            ))}
            {readable.length > 0 ? (
              <details>
                <summary className="cursor-pointer text-xs text-muted-foreground hover:text-foreground">
                  Raw output
                </summary>
                <div className="pt-1.5">
                  <PayloadView
                    label={`Output of ${step.node_id}`}
                    value={detail.output}
                    preview={detail.output_preview}
                    bytes={step.output_bytes}
                    onLoadFull={load("output")}
                  />
                </div>
              </details>
            ) : (
              <PayloadView
                label={`Output of ${step.node_id}`}
                value={detail.output}
                preview={detail.output_preview}
                bytes={step.output_bytes}
                onLoadFull={load("output")}
              />
            )}
          </section>
          <details ref={inputRef}>
            <summary className="cursor-pointer text-sm text-muted-foreground hover:text-foreground">
              Input
            </summary>
            <div className="pt-1.5">
              <PayloadView
                label={`Input of ${step.node_id}`}
                value={detail.input}
                preview={detail.input_preview}
                bytes={step.input_bytes}
                onLoadFull={load("input")}
              />
            </div>
          </details>
        </>
      )}
    </li>
  );
}

/** Every Step's tool calls, output and input on one page, so a run reads top to bottom. */
export function RunReport({
  organizationId,
  executionId,
  steps,
  approvals,
  selectedNodeId = null,
  scrollToSelected = false,
  onSelectNode,
  onShowOnGraph,
  nodeLabels,
}: {
  organizationId: string;
  executionId: string;
  steps: StepInfo[];
  /** Replaced in tests; defaults to the approvals API. */
  approvals?: ApprovalsApi;
  /** The node selected on the run graph: its card is highlighted. */
  selectedNodeId?: string | null;
  /** Scroll the selected card into view (the selection came from the graph). */
  scrollToSelected?: boolean;
  onSelectNode?: (nodeId: string) => void;
  onShowOnGraph?: (nodeId: string) => void;
  /** Node id to its name (from the run's workflow version), to title the cards. */
  nodeLabels?: Record<string, string>;
}) {
  // One card per node (its latest attempt), in the order the Steps started.
  const latest = new Map<string, StepInfo>();
  for (const s of steps) {
    const prev = latest.get(s.node_id);
    if (prev === undefined || s.attempt >= prev.attempt) latest.set(s.node_id, s);
  }
  const cards = [...latest.values()].filter((s) => s.parent_step_id === null);
  if (cards.length === 0) return null;
  return (
    <section aria-label="Run report" className="space-y-3">
      <h2 className="text-lg font-semibold tracking-tight">Run report</h2>
      <ol className="space-y-3">
        {cards.map((step, i) => (
          <StepCard
            key={step.node_id}
            organizationId={organizationId}
            executionId={executionId}
            step={step}
            index={i}
            {...(approvals ? { approvals } : {})}
            {...(nodeLabels?.[step.node_id] !== undefined
              ? { label: nodeLabels[step.node_id] }
              : {})}
            selected={step.node_id === selectedNodeId}
            scrollIntoView={scrollToSelected}
            {...(onSelectNode ? { onSelect: onSelectNode } : {})}
            {...(onShowOnGraph ? { onShowOnGraph } : {})}
          />
        ))}
      </ol>
    </section>
  );
}
