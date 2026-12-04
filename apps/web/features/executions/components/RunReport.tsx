"use client";

import { useEffect, useState } from "react";

import { getStepDetail, getStepPayload } from "../api";
import { escapeText } from "../model/payload";
import type { StepDetail, StepInfo } from "../model/schemas";

import { ApprovalActions, type ApprovalsApi } from "./ApprovalActions";
import { formatDuration } from "./format";
import { ToolCallItem } from "./Inspector";
import { PayloadView } from "./PayloadView";
import { StatusLabel } from "./StatusLabel";

type Loaded = { key: string; state: "ready"; detail: StepDetail } | { key: string; state: "error" };

function StepCard({
  organizationId,
  executionId,
  step,
  index,
  approvals,
}: {
  organizationId: string;
  executionId: string;
  step: StepInfo;
  index: number;
  approvals?: ApprovalsApi;
}) {
  const stepId = step.id;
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
    <li className="space-y-3 rounded-lg border bg-card p-4 shadow-sm">
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
        <span className="flex h-6 w-6 items-center justify-center rounded-full bg-muted text-xs font-medium">
          {String(index + 1)}
        </span>
        <h3 className="font-semibold">{escapeText(step.node_id)}</h3>
        <StatusLabel status={step.status} raw={step.rawStatus} />
        <span className="text-xs text-muted-foreground">
          {step.duration_ms !== null && formatDuration(step.duration_ms)}
          {step.usage !== null && ` · ${String(step.usage.total_tokens)} tokens`}
          {step.model !== null && ` · ${escapeText(step.model)}`}
        </span>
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
          <details>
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
}: {
  organizationId: string;
  executionId: string;
  steps: StepInfo[];
  /** Replaced in tests; defaults to the approvals API. */
  approvals?: ApprovalsApi;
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
          />
        ))}
      </ol>
    </section>
  );
}
