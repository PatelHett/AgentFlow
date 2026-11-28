"use client";

import { X } from "lucide-react";
import {
  useCallback,
  useEffect,
  useId,
  useMemo,
  useRef,
  useState,
  type KeyboardEvent,
} from "react";

import { Button } from "@/components/ui/button";

import { getStepDetail, getStepPayload, listLogs } from "../api";
import { escapeText } from "../model/payload";
import { skipLabel } from "../model/schemas";
import type { ExecutionEvent, StepDetail, StepInfo, ToolCall } from "../model/schemas";

import { formatDateTime, formatDuration } from "./format";
import { PayloadView } from "./PayloadView";
import { StatusLabel } from "./StatusLabel";

const TABS = [
  ["overview", "Overview"],
  ["io", "Input and output"],
  ["tools", "Tool calls"],
  ["usage", "Usage"],
  ["attempts", "Attempts and errors"],
  ["logs", "Logs"],
] as const;
type Tab = (typeof TABS)[number][0];

interface Props {
  organizationId: string;
  executionId: string;
  nodeId: string;
  attempts: StepInfo[]; // every attempt of this node, in attempt order
  liveLogs: readonly ExecutionEvent[]; // the live buffer, already filtered to this node
  logsDropped: boolean;
  onClose: () => void;
}

type Loaded =
  | { status: "loading" }
  | { status: "error" }
  | { status: "ready"; detail: StepDetail }
  | { status: "pending" }; // known only from a live event: its id arrives with the next refresh

function Field({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <div className="grid grid-cols-[9rem_1fr] gap-2 text-sm">
      <dt className="text-muted-foreground">{label}</dt>
      <dd className="min-w-0 break-words">{children}</dd>
    </div>
  );
}

export function ToolCallItem({ call }: { call: ToolCall }) {
  return (
    <li className="space-y-1.5 rounded-md border p-2 text-sm">
      {call.would_have_called ? (
        <>
          <p className="font-medium">
            Would have called <code className="font-mono">{escapeText(call.name)}</code>
          </p>
          <p className="text-xs text-muted-foreground">
            Not executed: the Agent received a synthetic &quot;not executed&quot; result.
          </p>
          <PayloadView label={`Arguments of ${call.name}`} value={call.arguments} bytes={null} />
        </>
      ) : (
        <>
          <p className="font-medium">
            <code className="font-mono">{escapeText(call.name)}</code>
            {call.duration_ms !== null && (
              <span className="ml-2 text-xs font-normal text-muted-foreground">
                {formatDuration(call.duration_ms)}
              </span>
            )}
          </p>
          {call.approval_state !== null && (
            <p className="text-xs text-amber-700 dark:text-amber-300">
              Approval {escapeText(call.approval_state)}
            </p>
          )}
          <p className="text-xs text-muted-foreground">Arguments</p>
          <PayloadView label={`Arguments of ${call.name}`} value={call.arguments} bytes={null} />
          {call.error !== null ? (
            <>
              <p className="text-xs text-muted-foreground">Error</p>
              <PayloadView label={`Error of ${call.name}`} value={call.error} bytes={null} />
            </>
          ) : call.approval_state === null ? (
            <>
              <p className="text-xs text-muted-foreground">Result</p>
              <PayloadView label={`Result of ${call.name}`} value={call.result} bytes={null} />
            </>
          ) : null}
        </>
      )}
    </li>
  );
}

function LogsTab({
  organizationId,
  executionId,
  nodeId,
  live,
  dropped,
}: {
  organizationId: string;
  executionId: string;
  nodeId: string;
  live: readonly ExecutionEvent[];
  dropped: boolean;
}) {
  const [history, setHistory] = useState<ExecutionEvent[]>([]);
  const [cursor, setCursor] = useState<string | null>(null);
  const [state, setState] = useState<"loading" | "ready" | "error">("loading");
  const started = useRef(false);

  const load = useCallback(
    async (next: string | null) => {
      setState("loading");
      try {
        const page = await listLogs(organizationId, executionId, { nodeId, cursor: next });
        setHistory((prev) => [...prev, ...page.items]);
        setCursor(page.next_cursor);
        setState("ready");
      } catch {
        setState("error");
      }
    },
    [organizationId, executionId, nodeId],
  );

  useEffect(() => {
    if (started.current) return;
    started.current = true;
    void load(null);
  }, [load]);

  const merged = useMemo(() => {
    const bySeq = new Map<number, ExecutionEvent>();
    for (const e of [...history, ...live]) bySeq.set(e.seq, e);
    return [...bySeq.values()].sort((a, b) => a.seq - b.seq);
  }, [history, live]);

  return (
    <div className="space-y-2">
      {dropped && (
        <p className="text-xs text-muted-foreground">
          Older log lines are not kept here. Load from history.
        </p>
      )}
      {merged.length === 0 && state === "ready" && (
        <p className="text-sm text-muted-foreground">No log lines for this Step</p>
      )}
      <ol aria-label="Log lines" className="space-y-1 font-mono text-xs">
        {merged.map((event) => (
          <li key={event.seq} className="break-words">
            <span className="text-muted-foreground">{formatDateTime(event.created_at)}</span>{" "}
            <span className="uppercase">{escapeText(event.level)}</span> {escapeText(event.message)}
          </li>
        ))}
      </ol>
      {state === "error" && (
        <p role="alert" className="text-xs text-destructive">
          The logs could not be loaded{" "}
          <Button
            variant="outline"
            size="sm"
            onClick={() => {
              void load(cursor);
            }}
          >
            Try again
          </Button>
        </p>
      )}
      {cursor !== null && state !== "loading" && (
        <Button
          variant="outline"
          size="sm"
          onClick={() => {
            void load(cursor);
          }}
        >
          Load more
        </Button>
      )}
    </div>
  );
}

export function Inspector({
  organizationId,
  executionId,
  nodeId,
  attempts,
  liveLogs,
  logsDropped,
  onClose,
}: Props) {
  const latest = attempts[attempts.length - 1] as StepInfo;
  // null follows the latest attempt (a retry that starts while this is open is shown at once).
  const [chosenAttempt, setChosenAttempt] = useState<number | null>(null);
  const [tab, setTab] = useState<Tab>("overview");
  const [result, setResult] = useState<{ key: string; loaded: Loaded } | null>(null);
  const [reload, setReload] = useState(0);
  const id = useId();
  const tabRefs = useRef<(HTMLButtonElement | null)[]>([]);

  const current =
    chosenAttempt === null ? latest : (attempts.find((a) => a.attempt === chosenAttempt) ?? latest);
  const currentId = current.id;
  // The status is part of the key so a Step that finishes while open shows its final payloads.
  const requestKey = `${currentId ?? "-"}:${current.rawStatus}:${String(reload)}`;
  const loaded: Loaded =
    currentId === null
      ? { status: "pending" }
      : result?.key === requestKey
        ? result.loaded
        : { status: "loading" };

  useEffect(() => {
    if (currentId === null) return;
    const guard = { cancelled: false };
    getStepDetail(organizationId, executionId, currentId).then(
      (detail) => {
        if (!guard.cancelled) setResult({ key: requestKey, loaded: { status: "ready", detail } });
      },
      () => {
        if (!guard.cancelled) setResult({ key: requestKey, loaded: { status: "error" } });
      },
    );
    return () => {
      guard.cancelled = true;
    };
  }, [organizationId, executionId, currentId, requestKey]);

  const onTabKey = (event: KeyboardEvent<HTMLButtonElement>, index: number) => {
    const move = (next: number) => {
      const target = (next + TABS.length) % TABS.length;
      setTab((TABS[target] as (typeof TABS)[number])[0]);
      tabRefs.current[target]?.focus();
      event.preventDefault();
    };
    if (event.key === "ArrowRight") move(index + 1);
    else if (event.key === "ArrowLeft") move(index - 1);
    else if (event.key === "Home") move(0);
    else if (event.key === "End") move(TABS.length - 1);
  };

  const detail = loaded.status === "ready" ? loaded.detail : null;
  const part = (kind: "input" | "output"): React.ReactNode => {
    if (detail === null || current.id === null) return null;
    const value = kind === "input" ? detail.input : detail.output;
    const preview = kind === "input" ? detail.input_preview : detail.output_preview;
    const bytes = kind === "input" ? current.input_bytes : current.output_bytes;
    const stepId = current.id;
    return (
      <section className="space-y-1.5">
        <h3 className="text-sm font-medium">{kind === "input" ? "Input" : "Output"}</h3>
        <PayloadView
          label={kind === "input" ? "Input" : "Output"}
          value={value}
          preview={preview}
          bytes={bytes}
          onLoadFull={async () =>
            (await getStepPayload(organizationId, executionId, stepId, kind)).data
          }
        />
      </section>
    );
  };

  return (
    <aside aria-label={`Step ${nodeId}`} className="space-y-3 rounded-md border p-3">
      <div className="flex items-start justify-between gap-2">
        <div className="min-w-0 space-y-1">
          <h2 className="truncate text-base font-semibold">{escapeText(nodeId)}</h2>
          <StatusLabel status={current.status} raw={current.rawStatus} />
        </div>
        <Button variant="ghost" size="sm" aria-label="Close inspector" onClick={onClose}>
          <X aria-hidden="true" className="h-4 w-4" />
        </Button>
      </div>

      {attempts.length > 1 && (
        <label className="flex items-center gap-2 text-sm">
          <span className="text-muted-foreground">Attempt</span>
          <select
            value={current.attempt}
            onChange={(event) => {
              setChosenAttempt(Number(event.target.value));
            }}
            className="rounded border bg-background px-1 py-0.5 text-sm"
          >
            {attempts.map((a) => (
              <option key={a.attempt} value={a.attempt}>
                {String(a.attempt)}
              </option>
            ))}
          </select>
        </label>
      )}

      <div role="tablist" aria-label="Step details" className="flex flex-wrap gap-1 border-b">
        {TABS.map(([key, label], index) => (
          <button
            key={key}
            ref={(el) => {
              tabRefs.current[index] = el;
            }}
            type="button"
            role="tab"
            id={`${id}-tab-${key}`}
            aria-selected={tab === key}
            aria-controls={`${id}-panel`}
            tabIndex={tab === key ? 0 : -1}
            onClick={() => {
              setTab(key);
            }}
            onKeyDown={(event) => {
              onTabKey(event, index);
            }}
            className={`rounded-t px-2 py-1 text-sm ${tab === key ? "border-b-2 border-primary font-medium" : "text-muted-foreground"}`}
          >
            {label}
          </button>
        ))}
      </div>

      <div
        role="tabpanel"
        id={`${id}-panel`}
        aria-labelledby={`${id}-tab-${tab}`}
        className="space-y-3"
      >
        {tab === "overview" && (
          <dl className="space-y-1.5">
            <Field label="Status">
              <StatusLabel status={current.status} raw={current.rawStatus} />
            </Field>
            {current.status === "WAITING_APPROVAL" && (
              <Field label="State">Waiting for approval. Decisions are made elsewhere.</Field>
            )}
            <Field label="Node">{escapeText(nodeId)}</Field>
            <Field label="Attempt">
              {String(current.attempt)}
              {attempts.length > 1 ? ` of ${String(attempts.length)}` : ""}
            </Field>
            {current.started_at !== null && (
              <Field label="Started">{formatDateTime(current.started_at)}</Field>
            )}
            {current.duration_ms !== null && (
              <Field label="Duration">{formatDuration(current.duration_ms)}</Field>
            )}
            {current.skip_reason !== null && (
              <Field label="Skipped because">{escapeText(skipLabel(current.skip_reason))}</Field>
            )}
            {current.branch !== null && (
              <Field label="Branch took">{escapeText(current.branch)}</Field>
            )}
            {current.join !== null && (
              <Field label="Join">
                {escapeText(current.join.policy)}:{" "}
                {current.join.inputs
                  .map((i) => `${escapeText(i.node_id)} ${escapeText(i.status)}`)
                  .join(", ")}
              </Field>
            )}
            {current.for_each !== null && (
              <Field label="For-Each">
                {String(current.for_each.count)} items, {String(current.for_each.failed)} failed
              </Field>
            )}
            {current.trace_id !== null && (
              <Field label="Trace id">{escapeText(current.trace_id)}</Field>
            )}
            {current.parent_step_id !== null && (
              <Field label="Parent Step">{escapeText(current.parent_step_id)}</Field>
            )}
            {current.iteration_index !== null && (
              <Field label="Iteration">
                {String(current.iteration_index)}
                {current.iteration_total !== null ? ` of ${String(current.iteration_total)}` : ""}
              </Field>
            )}
            {current.model !== null && <Field label="Model">{escapeText(current.model)}</Field>}
            {detail?.agent_version_id != null && (
              <Field label="Agent Version">{escapeText(detail.agent_version_id)}</Field>
            )}
          </dl>
        )}

        {tab !== "overview" && tab !== "logs" && loaded.status === "loading" && (
          <p className="text-sm text-muted-foreground">Loading…</p>
        )}
        {tab !== "overview" && tab !== "logs" && loaded.status === "pending" && (
          <p className="text-sm text-muted-foreground">
            Details load after the next refresh of this Execution.
          </p>
        )}
        {tab !== "logs" && loaded.status === "error" && (
          <div role="alert" className="space-y-2 text-sm text-destructive">
            <p>The Step details could not be loaded</p>
            <Button
              variant="outline"
              size="sm"
              onClick={() => {
                setReload((n) => n + 1);
              }}
            >
              Try again
            </Button>
          </div>
        )}

        {tab === "io" && detail !== null && (
          <div className="space-y-3">
            {part("input")}
            {part("output")}
            <p className="text-xs text-muted-foreground">
              Sensitive values are redacted before they are stored and again when shown. Redaction
              is heuristic and cannot catch every secret format.
            </p>
          </div>
        )}

        {tab === "tools" &&
          detail !== null &&
          (detail.tool_calls.length === 0 ? (
            <p className="text-sm text-muted-foreground">This Step made no Tool calls</p>
          ) : (
            <ol aria-label="Tool calls" className="space-y-2">
              {detail.tool_calls.map((call, index) => (
                <ToolCallItem key={`${call.name}-${String(index)}`} call={call} />
              ))}
            </ol>
          ))}

        {tab === "usage" && (
          <dl className="space-y-1.5">
            <Field label="Model">
              {current.model !== null ? escapeText(current.model) : "Not recorded"}
            </Field>
            <Field label="Provider">Not recorded</Field>
            {current.usage === null ? (
              <Field label="LLM calls">This Step made no LLM calls</Field>
            ) : (
              <>
                <Field label="LLM calls">{String(current.usage.llm_calls)}</Field>
                <Field label="Prompt tokens">{String(current.usage.prompt_tokens)}</Field>
                <Field label="Completion tokens">{String(current.usage.completion_tokens)}</Field>
                <Field label="Total tokens">{String(current.usage.total_tokens)}</Field>
                <Field label="Estimated cost">
                  {current.usage.estimated_cost_usd === null
                    ? "Unknown"
                    : `$${current.usage.estimated_cost_usd}${current.usage.cost_complete ? "" : " (partial)"}`}
                </Field>
              </>
            )}
          </dl>
        )}

        {tab === "attempts" && detail?.evaluation != null && (
          <section className="mb-3 space-y-1 text-sm">
            <ol aria-label="Evaluation attempts" className="space-y-1">
              {detail.evaluation.attempts.map((a, index) => (
                <li key={index} className="rounded-md border p-2">
                  {`Attempt ${String(a.attempt)} · ${a.phase === "generation" ? "Agent run" : "Evaluator"}${
                    a.verdict !== null ? ` · ${a.verdict}` : ""
                  } · ${String(a.tokens)} tokens`}
                  {a.reasons.length > 0 && (
                    <span className="block text-xs text-muted-foreground">
                      {escapeText(a.reasons.join("; "))}
                    </span>
                  )}
                </li>
              ))}
            </ol>
            {detail.evaluation.outcome === "exhausted_returned_unverified" && (
              <p className="text-xs font-semibold text-amber-700 dark:text-amber-300">
                Unverified: the last output failed the rubric
              </p>
            )}
          </section>
        )}

        {tab === "attempts" && (
          <ol aria-label="Attempts" className="space-y-2">
            {attempts.map((a) => {
              const final = a.attempt === latest.attempt && a.status === "FAILED";
              return (
                <li
                  key={a.attempt}
                  className={`space-y-1 rounded-md border p-2 text-sm ${final ? "border-red-600" : ""}`}
                >
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="font-medium">Attempt {String(a.attempt)}</span>
                    <StatusLabel status={a.status} raw={a.rawStatus} />
                    {final && (
                      <span className="text-xs font-semibold text-red-700 dark:text-red-300">
                        Final failure
                      </span>
                    )}
                  </div>
                  <div className="text-xs text-muted-foreground">
                    {a.started_at !== null && <span>{formatDateTime(a.started_at)} </span>}
                    {a.duration_ms !== null && <span>{formatDuration(a.duration_ms)}</span>}
                  </div>
                  {a.error !== null && (
                    <p className="break-words">
                      {typeof a.error["type"] === "string" && (
                        <span className="font-mono text-xs">{escapeText(a.error["type"])}: </span>
                      )}
                      {escapeText(a.failure_reason ?? "")}
                    </p>
                  )}
                </li>
              );
            })}
          </ol>
        )}

        {tab === "logs" && (
          <LogsTab
            key={nodeId}
            organizationId={organizationId}
            executionId={executionId}
            nodeId={nodeId}
            live={liveLogs}
            dropped={logsDropped}
          />
        )}
      </div>
    </aside>
  );
}
