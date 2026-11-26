/**
 * Defensive parsing of everything the Executions UI receives (ADR-032): the backend is the
 * authority and the UI never trusts what it gets. A value that does not parse is dropped by the
 * caller (and counted), never rendered. Unknown status or kind values survive as `unknown`.
 */

export const STEP_STATUSES = [
  "PENDING",
  "RUNNING",
  "WAITING_APPROVAL",
  "COMPLETED",
  "FAILED",
  "SKIPPED",
  "CANCELLED",
] as const;
export type StepStatus = (typeof STEP_STATUSES)[number] | "UNKNOWN";

export const EXECUTION_STATUSES = [
  "PENDING",
  "RUNNING",
  "WAITING_APPROVAL",
  "COMPLETED",
  "FAILED",
  "CANCELLED",
] as const;
export type ExecutionStatus = (typeof EXECUTION_STATUSES)[number] | "UNKNOWN";

export const TERMINAL_EXECUTION: readonly string[] = ["COMPLETED", "FAILED", "CANCELLED"];

export interface Usage {
  llm_calls: number;
  prompt_tokens: number;
  completion_tokens: number;
  total_tokens: number;
  estimated_cost_usd: string | null;
  cost_complete: boolean;
}

export interface ToolCall {
  name: string;
  arguments: unknown;
  result: unknown;
  error: unknown;
  duration_ms: number | null;
  would_have_called: boolean;
  approval_state: string | null;
}

/** A Step as the Timeline needs it (the summary form; the detail adds payloads). */
export interface StepInfo {
  id: string | null; // null for a Step known only from a live event until the next reconcile
  node_id: string;
  attempt: number;
  status: StepStatus;
  rawStatus: string; // shown (escaped) when the status is unknown
  error: Record<string, unknown> | null;
  failure_reason: string | null;
  started_at: string | null;
  finished_at: string | null;
  duration_ms: number | null;
  usage: Usage | null;
  trace_id: string | null;
  input_bytes: number | null;
  output_bytes: number | null;
  model: string | null;
  skip_reason: string | null;
  parent_step_id: string | null;
  iteration_index: number | null;
  iteration_total: number | null;
  branch: string | null; // ADR-024: the path a Branch chose
  join: JoinInfo | null; // ADR-024: a Join's policy and the outcome of each incoming path
  for_each: ForEachInfo | null; // ADR-024: items and failures of a For-Each
  tool_call_count: number;
  would_have_called: boolean;
}

export interface JoinInfo {
  policy: string;
  inputs: { node_id: string; status: string }[];
}

export interface ForEachInfo {
  count: number;
  failed: number;
}

export function parseJoin(v: unknown): JoinInfo | null {
  if (!isObj(v)) return null;
  const policy = str(v["policy"]);
  if (policy === null) return null;
  const raw = Array.isArray(v["inputs"]) ? (v["inputs"] as unknown[]) : [];
  const inputs = raw.flatMap((i) => {
    if (!isObj(i)) return [];
    const node = str(i["node_id"]);
    const status = str(i["status"]);
    return node !== null && status !== null ? [{ node_id: node, status }] : [];
  });
  return { policy, inputs };
}

export function parseForEach(v: unknown): ForEachInfo | null {
  if (!isObj(v)) return null;
  const count = int(v["count"]);
  return count === null ? null : { count, failed: int(v["failed"]) ?? 0 };
}

/** A skip reason as shown: the worker writes slugs such as `branch_not_taken`. */
export function skipLabel(reason: string): string {
  return reason.replace(/_/g, " ");
}

/** ADR-027: one Agent attempt or Evaluator call inside a Step. */
export interface EvaluationAttempt {
  attempt: number;
  phase: "generation" | "evaluation";
  verdict: string | null;
  reasons: string[];
  tokens: number;
  carried: boolean;
}

export interface Evaluation {
  outcome: string;
  verified: boolean;
  attempts: EvaluationAttempt[];
}

/** The detail form of a Step: payloads (or a preview when over 64 KiB) and Tool calls. */
export interface StepDetail extends StepInfo {
  input: Record<string, unknown> | null;
  output: Record<string, unknown> | null;
  input_preview: string | null;
  output_preview: string | null;
  tool_calls: ToolCall[];
  agent_version_id: string | null;
  settings_snapshot: Record<string, unknown> | null;
  evaluation: Evaluation | null;
}

export interface ExecutionInfo {
  id: string;
  workflow_id: string;
  workflow_version_id: string;
  trigger_type: string;
  status: ExecutionStatus;
  rawStatus: string;
  failure_reason: string | null;
  trace_id: string | null;
  created_at: string;
  started_at: string | null;
  finished_at: string | null;
  duration_ms: number | null;
  usage: Usage | null;
  playground: boolean;
}

export interface ExecutionDetail {
  execution: ExecutionInfo;
  steps: StepInfo[];
  steps_total: number;
  last_event_seq: number;
}

export interface ExecutionEvent {
  seq: number;
  execution_id: string;
  node_id: string | null;
  attempt: number | null;
  kind: "execution.status" | "step.status" | "log";
  level: string;
  message: string;
  status: string | null;
  data: Record<string, unknown> | null;
  created_at: string;
}

type Obj = Record<string, unknown>;

const isObj = (v: unknown): v is Obj => typeof v === "object" && v !== null && !Array.isArray(v);
const str = (v: unknown): string | null => (typeof v === "string" ? v : null);
const int = (v: unknown): number | null =>
  typeof v === "number" && Number.isInteger(v) && v >= 0 ? v : null;

function stepStatus(raw: string): StepStatus {
  return (STEP_STATUSES as readonly string[]).includes(raw) ? (raw as StepStatus) : "UNKNOWN";
}
function executionStatus(raw: string): ExecutionStatus {
  return (EXECUTION_STATUSES as readonly string[]).includes(raw)
    ? (raw as ExecutionStatus)
    : "UNKNOWN";
}

export function parseUsage(v: unknown): Usage | null {
  if (!isObj(v)) return null;
  const prompt = int(v["prompt_tokens"]);
  const completion = int(v["completion_tokens"]);
  if (prompt === null || completion === null) return null;
  return {
    llm_calls: int(v["llm_calls"]) ?? 0,
    prompt_tokens: prompt,
    completion_tokens: completion,
    total_tokens: int(v["total_tokens"]) ?? prompt + completion,
    estimated_cost_usd: str(v["estimated_cost_usd"]),
    cost_complete: v["cost_complete"] === true,
  };
}

export function parseStepInfo(v: unknown): StepInfo | null {
  if (!isObj(v)) return null;
  const id = str(v["id"]);
  const node = str(v["node_id"]);
  const attempt = int(v["attempt"]);
  const raw = str(v["status"]);
  if (id === null || node === null || attempt === null || attempt < 1 || raw === null) return null;
  return {
    id,
    node_id: node,
    attempt,
    status: stepStatus(raw),
    rawStatus: raw,
    error: isObj(v["error"]) ? v["error"] : null,
    failure_reason: str(v["failure_reason"]),
    started_at: str(v["started_at"]),
    finished_at: str(v["finished_at"]),
    duration_ms: int(v["duration_ms"]),
    usage: parseUsage(v["usage"]),
    trace_id: str(v["trace_id"]),
    input_bytes: int(v["input_bytes"]),
    output_bytes: int(v["output_bytes"]),
    model: str(v["model"]),
    skip_reason: str(v["skip_reason"]),
    parent_step_id: str(v["parent_step_id"]),
    iteration_index: int(v["iteration_index"]),
    iteration_total: int(v["iteration_total"]),
    branch: str(v["branch"]),
    join: parseJoin(v["join"]),
    for_each: parseForEach(v["for_each"]),
    tool_call_count: int(v["tool_call_count"]) ?? 0,
    would_have_called: v["would_have_called"] === true,
  };
}

function parseToolCall(v: unknown): ToolCall | null {
  if (!isObj(v)) return null;
  const name = str(v["name"]);
  if (name === null) return null;
  return {
    name,
    arguments: v["arguments"] ?? null,
    result: v["result"] ?? null,
    error: v["error"] ?? null,
    duration_ms: int(v["duration_ms"]),
    would_have_called: v["would_have_called"] === true,
    approval_state: str(v["approval_state"]),
  };
}

function parseEvaluation(v: unknown): Evaluation | null {
  if (!isObj(v) || !Array.isArray(v["attempts"])) return null;
  const attempts: EvaluationAttempt[] = [];
  for (const raw of v["attempts"]) {
    if (!isObj(raw)) continue;
    const attempt = int(raw["attempt"]);
    const phase = raw["phase"];
    if (attempt === null || (phase !== "generation" && phase !== "evaluation")) continue;
    attempts.push({
      attempt,
      phase,
      verdict: str(raw["verdict"]),
      reasons: Array.isArray(raw["reasons"])
        ? raw["reasons"].filter((r): r is string => typeof r === "string")
        : [],
      tokens: (int(raw["prompt_tokens"]) ?? 0) + (int(raw["completion_tokens"]) ?? 0),
      carried: raw["carried"] === true,
    });
  }
  return { outcome: str(v["outcome"]) ?? "", verified: v["verified"] === true, attempts };
}

export function parseStepDetail(v: unknown): StepDetail | null {
  const base = parseStepInfo(v);
  if (base === null || !isObj(v)) return null;
  const calls = Array.isArray(v["tool_calls"]) ? v["tool_calls"] : [];
  return {
    ...base,
    input: isObj(v["input"]) ? v["input"] : null,
    output: isObj(v["output"]) ? v["output"] : null,
    input_preview: str(v["input_preview"]),
    output_preview: str(v["output_preview"]),
    tool_calls: calls.map(parseToolCall).filter((c): c is ToolCall => c !== null),
    agent_version_id: str(v["agent_version_id"]),
    settings_snapshot: isObj(v["settings_snapshot"]) ? v["settings_snapshot"] : null,
    evaluation: parseEvaluation(v["evaluation"]),
  };
}

export function parseExecutionInfo(v: unknown): ExecutionInfo | null {
  if (!isObj(v)) return null;
  const id = str(v["id"]);
  const raw = str(v["status"]);
  const created = str(v["created_at"]);
  if (id === null || raw === null || created === null) return null;
  return {
    id,
    workflow_id: str(v["workflow_id"]) ?? "",
    workflow_version_id: str(v["workflow_version_id"]) ?? "",
    trigger_type: str(v["trigger_type"]) ?? "unknown",
    status: executionStatus(raw),
    rawStatus: raw,
    failure_reason: str(v["failure_reason"]),
    trace_id: str(v["trace_id"]),
    created_at: created,
    started_at: str(v["started_at"]),
    finished_at: str(v["finished_at"]),
    duration_ms: int(v["duration_ms"]),
    usage: parseUsage(v["usage"]),
    playground: v["playground"] === true,
  };
}

/** The detail (summary form) of an Execution. A Step that fails to parse is dropped. */
export function parseExecutionDetail(v: unknown): ExecutionDetail | null {
  const execution = parseExecutionInfo(v);
  if (execution === null || !isObj(v)) return null;
  const raw = Array.isArray(v["steps"]) ? v["steps"] : [];
  const steps = raw.map(parseStepInfo).filter((s): s is StepInfo => s !== null);
  return {
    execution,
    steps,
    steps_total: int(v["steps_total"]) ?? steps.length,
    last_event_seq: int(v["last_event_seq"]) ?? 0,
  };
}

const KINDS = ["execution.status", "step.status", "log"] as const;

export function parseEvent(v: unknown): ExecutionEvent | null {
  if (!isObj(v)) return null;
  const seq = int(v["seq"]);
  const executionId = str(v["execution_id"]);
  const kind = str(v["kind"]);
  const created = str(v["created_at"]);
  if (seq === null || executionId === null || kind === null || created === null) return null;
  if (!(KINDS as readonly string[]).includes(kind)) return null;
  const node = v["node_id"];
  if (node !== null && node !== undefined && typeof node !== "string") return null;
  return {
    seq,
    execution_id: executionId,
    node_id: typeof node === "string" ? node : null,
    attempt: int(v["attempt"]),
    kind: kind as ExecutionEvent["kind"],
    level: str(v["level"]) ?? "info",
    message: str(v["message"]) ?? "",
    status: str(v["status"]),
    data: isObj(v["data"]) ? v["data"] : null,
    created_at: created,
  };
}

export interface Page<T> {
  items: T[];
  next_cursor: string | null;
}

export function parsePage<T>(v: unknown, item: (x: unknown) => T | null): Page<T> | null {
  if (!isObj(v) || !Array.isArray(v["items"])) return null;
  return {
    items: v["items"].map(item).filter((x): x is T => x !== null),
    next_cursor: str(v["next_cursor"]),
  };
}

export const UUID_RE = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
