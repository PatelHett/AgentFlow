/**
 * The pure Timeline model (ADR-032): a reducer over events keyed by `seq`, and the row builder.
 *
 * Order never matters. Every field a Step takes from an event is last-writer-wins by `seq`, so a
 * duplicate is a no-op, a late lower `seq` cannot undo a newer status, and a gap is just a gap.
 * The authoritative summary (`reconcile`) carries the highest `seq` it reflects; events at or below
 * that are already in it.
 *
 * ADR-024 structure: the worker writes `parent_step_id` (the For-Each Step), `iteration_index` and
 * `iteration_total` on body Steps, `branch` on a Branch, `join` (policy and path outcomes) on a Join
 * and `for_each` (count, failed) on a For-Each. `buildRows` nests, orders and groups them
 * (`childStats`, `parallelGroup`); `Timeline.tsx` and the Inspector render them.
 */
import {
  parseForEach,
  parseJoin,
  parseUsage,
  type ExecutionDetail,
  type ExecutionEvent,
  type ExecutionInfo,
  type StepInfo,
  type StepStatus,
} from "./schemas";

export const LOG_BUFFER_LIMIT = 5000;

interface StepRecord {
  info: StepInfo;
  seq: number; // seq of the newest event (or snapshot) the status fields come from
  baseSeq: number; // the snapshot watermark this record was last merged with (0: live-only)
  firstSeq: number; // lowest seq seen for it, orders live-only Steps
  index: number | null; // position in the server's summary
}

export interface TimelineState {
  execution: ExecutionInfo;
  executionSeq: number;
  steps: ReadonlyMap<string, StepRecord>;
  logs: readonly ExecutionEvent[];
  logsDropped: boolean;
  maxSeq: number;
  /** True once a reconcile corrected or added something the stream had not delivered. */
  recovered: boolean;
}

const keyOf = (node: string, attempt: number) => `${node}#${String(attempt)}`;
const TERMINAL_STEP = new Set<string>(["COMPLETED", "FAILED", "CANCELLED"]);

export function createTimeline(detail: ExecutionDetail): TimelineState {
  const steps = new Map<string, StepRecord>();
  detail.steps.forEach((info, index) => {
    steps.set(keyOf(info.node_id, info.attempt), {
      info,
      seq: detail.last_event_seq,
      baseSeq: detail.last_event_seq,
      firstSeq: 0,
      index,
    });
  });
  return {
    execution: detail.execution,
    executionSeq: detail.last_event_seq,
    steps,
    logs: [],
    logsDropped: false,
    maxSeq: detail.last_event_seq,
    recovered: false,
  };
}

function placeholder(event: ExecutionEvent, node: string, attempt: number): StepRecord {
  return {
    info: {
      id: null,
      node_id: node,
      attempt,
      status: "PENDING",
      rawStatus: "PENDING",
      error: null,
      failure_reason: null,
      started_at: null,
      finished_at: null,
      duration_ms: null,
      usage: null,
      trace_id: null,
      input_bytes: null,
      output_bytes: null,
      model: null,
      skip_reason: null,
      parent_step_id: null,
      iteration_index: null,
      iteration_total: null,
      branch: null,
      join: null,
      for_each: null,
      tool_call_count: 0,
      would_have_called: false,
    },
    seq: 0,
    baseSeq: 0,
    firstSeq: event.seq,
    index: null,
  };
}

const STATUSES = new Set([
  "PENDING",
  "RUNNING",
  "WAITING_APPROVAL",
  "COMPLETED",
  "FAILED",
  "SKIPPED",
  "CANCELLED",
]);

function message(error: unknown): string | null {
  if (typeof error === "object" && error !== null) {
    const m = (error as Record<string, unknown>)["message"];
    if (typeof m === "string" && m) return m;
    const t = (error as Record<string, unknown>)["type"];
    if (typeof t === "string" && t) return t;
  }
  return null;
}

function durationOf(info: StepInfo): number | null {
  if (info.started_at === null || info.finished_at === null) return null;
  return Math.max(0, Date.parse(info.finished_at) - Date.parse(info.started_at));
}

function applyStepEvent(record: StepRecord, event: ExecutionEvent): StepRecord {
  let info = record.info;
  const status =
    event.status ?? (typeof event.data?.["status"] === "string" ? event.data["status"] : null);
  if (status !== null && event.seq > record.baseSeq) {
    // Timing facts are order independent: one RUNNING and at most one terminal event per attempt.
    if (status === "RUNNING") {
      const started = info.started_at;
      info = {
        ...info,
        started_at:
          started === null || Date.parse(event.created_at) < Date.parse(started)
            ? event.created_at
            : started,
      };
    } else if (TERMINAL_STEP.has(status)) {
      info = { ...info, finished_at: event.created_at };
    }
    info = { ...info, duration_ms: durationOf(info) };
  }
  let seq = record.seq;
  if (event.seq > record.seq) {
    seq = event.seq;
    const data = event.data ?? {};
    const error = data["error"];
    const known = status !== null && STATUSES.has(status);
    info = {
      ...info,
      status: known ? (status as StepStatus) : status === null ? info.status : "UNKNOWN",
      rawStatus: status ?? info.rawStatus,
      error:
        typeof error === "object" && error !== null ? (error as Record<string, unknown>) : null,
      failure_reason: message(error),
      skip_reason: typeof data["skip_reason"] === "string" ? data["skip_reason"] : info.skip_reason,
      model: typeof data["model"] === "string" ? data["model"] : info.model,
      branch: typeof data["branch"] === "string" ? data["branch"] : info.branch,
      join: parseJoin(data["join"]) ?? info.join,
      for_each: parseForEach(data["for_each"]) ?? info.for_each,
      usage: parseUsage(data["usage"]) ?? info.usage,
    };
  }
  return {
    ...record,
    info,
    seq,
    firstSeq: record.firstSeq === 0 ? event.seq : Math.min(record.firstSeq, event.seq),
  };
}

function applyExecutionEvent(
  state: TimelineState,
  event: ExecutionEvent,
): Pick<TimelineState, "execution" | "executionSeq"> {
  if (event.seq <= state.executionSeq || event.status === null) {
    return { execution: state.execution, executionSeq: state.executionSeq };
  }
  const known = ["PENDING", "RUNNING", "WAITING_APPROVAL", "COMPLETED", "FAILED", "CANCELLED"];
  const terminal = ["COMPLETED", "FAILED", "CANCELLED"].includes(event.status);
  const error = event.data?.["error"];
  const execution: ExecutionInfo = {
    ...state.execution,
    status: known.includes(event.status) ? (event.status as ExecutionInfo["status"]) : "UNKNOWN",
    rawStatus: event.status,
    finished_at: terminal ? event.created_at : state.execution.finished_at,
    failure_reason: message(error) ?? state.execution.failure_reason,
  };
  if (terminal && execution.started_at !== null) {
    execution.duration_ms = Math.max(
      0,
      Date.parse(event.created_at) - Date.parse(execution.started_at),
    );
  }
  return { execution, executionSeq: event.seq };
}

function insertLog(logs: ExecutionEvent[], event: ExecutionEvent): void {
  let lo = 0;
  let hi = logs.length;
  while (lo < hi) {
    const mid = (lo + hi) >> 1;
    if ((logs[mid] as ExecutionEvent).seq < event.seq) lo = mid + 1;
    else hi = mid;
  }
  if (logs[lo]?.seq === event.seq) return; // duplicate
  logs.splice(lo, 0, event);
}

/** Apply a batch of events. Safe in any order, with duplicates and gaps. */
export function applyEvents(
  state: TimelineState,
  events: readonly ExecutionEvent[],
): TimelineState {
  if (events.length === 0) return state;
  const steps = new Map(state.steps);
  const logs = [...state.logs];
  let next = state;
  let maxSeq = state.maxSeq;
  let logsDropped = state.logsDropped;
  for (const event of events) {
    maxSeq = Math.max(maxSeq, event.seq);
    if (event.kind === "log") {
      insertLog(logs, event);
      if (logs.length > LOG_BUFFER_LIMIT) {
        logs.shift();
        logsDropped = true;
      }
    } else if (event.kind === "execution.status") {
      next = { ...next, ...applyExecutionEvent(next, event) };
    } else if (event.node_id !== null && event.attempt !== null) {
      const key = keyOf(event.node_id, event.attempt);
      const record = steps.get(key) ?? placeholder(event, event.node_id, event.attempt);
      steps.set(key, applyStepEvent(record, event));
    }
  }
  return { ...next, steps, logs, logsDropped, maxSeq };
}

/** Merge the authoritative summary: what the stream already delivered beyond it is kept. */
export function reconcile(state: TimelineState, detail: ExecutionDetail): TimelineState {
  const watermark = detail.last_event_seq;
  const steps = new Map<string, StepRecord>();
  let recovered = state.recovered;
  detail.steps.forEach((info, index) => {
    const key = keyOf(info.node_id, info.attempt);
    const existing = state.steps.get(key);
    if (existing === undefined || existing.info.status !== info.status) recovered = true;
    if (existing !== undefined && existing.seq > watermark) {
      const {
        status,
        rawStatus,
        error,
        failure_reason,
        started_at,
        finished_at,
        duration_ms,
        skip_reason,
        branch,
        join,
        for_each,
      } = existing.info;
      steps.set(key, {
        ...existing,
        info: {
          ...info,
          status,
          rawStatus,
          error,
          failure_reason,
          started_at,
          finished_at,
          duration_ms,
          skip_reason,
          branch: branch ?? info.branch,
          join: join ?? info.join,
          for_each: for_each ?? info.for_each,
        },
        baseSeq: watermark,
        index,
      });
    } else {
      steps.set(key, {
        info,
        seq: Math.max(watermark, existing?.seq ?? 0),
        baseSeq: watermark,
        firstSeq: existing?.firstSeq ?? 0,
        index,
      });
    }
  });
  for (const [key, record] of state.steps) {
    if (!steps.has(key)) steps.set(key, { ...record, index: null });
  }
  const takeExecution = watermark >= state.executionSeq;
  return {
    ...state,
    steps,
    execution: takeExecution ? detail.execution : state.execution,
    executionSeq: Math.max(watermark, state.executionSeq),
    maxSeq: Math.max(state.maxSeq, watermark),
    recovered,
  };
}

export function stepsOf(state: TimelineState): StepInfo[] {
  return [...state.steps.values()]
    .sort(
      (a, b) =>
        (a.index ?? Number.MAX_SAFE_INTEGER) - (b.index ?? Number.MAX_SAFE_INTEGER) ||
        a.firstSeq - b.firstSeq ||
        a.info.node_id.localeCompare(b.info.node_id) ||
        a.info.attempt - b.info.attempt,
    )
    .map((r) => r.info);
}

// --- rows ---------------------------------------------------------------------------------------

export interface ChildStats {
  total: number;
  completed: number;
  failed: number;
  running: number;
  skipped: number;
}

export interface TimelineRow {
  key: string; // `node:<node id>` or `attempt:<node id>#<n>`
  kind: "node" | "attempt";
  nodeId: string;
  depth: number;
  step: StepInfo; // a node row shows its latest attempt
  attemptCount: number;
  childCount: number;
  childStats: ChildStats | null;
  expandable: boolean;
  expanded: boolean;
  parallelGroup: string | null;
  /** The worst status among this row and its descendants (shown while the group is collapsed). */
  worstStatus: StepStatus;
}

interface NodeGroup {
  nodeId: string;
  attempts: StepInfo[];
  latest: StepInfo;
  order: number;
  children: NodeGroup[];
}

const SEVERITY: Record<StepStatus, number> = {
  FAILED: 7,
  UNKNOWN: 6,
  WAITING_APPROVAL: 5,
  RUNNING: 4,
  CANCELLED: 3,
  PENDING: 2,
  COMPLETED: 1,
  SKIPPED: 0,
};
const worse = (a: StepStatus, b: StepStatus): StepStatus => (SEVERITY[b] > SEVERITY[a] ? b : a);

function worstOf(group: NodeGroup): StepStatus {
  return group.children.reduce<StepStatus>((acc, c) => worse(acc, worstOf(c)), group.latest.status);
}

function statsOf(group: NodeGroup): ChildStats | null {
  if (group.children.length === 0) return null;
  const stats: ChildStats = {
    total: group.children.length,
    completed: 0,
    failed: 0,
    running: 0,
    skipped: 0,
  };
  for (const child of group.children) {
    const s = worstOf(child);
    if (s === "COMPLETED") stats.completed += 1;
    else if (s === "FAILED") stats.failed += 1;
    else if (s === "RUNNING" || s === "WAITING_APPROVAL") stats.running += 1;
    else if (s === "SKIPPED") stats.skipped += 1;
  }
  return stats;
}

function groupSteps(steps: StepInfo[]): { roots: NodeGroup[] } {
  const byNode = new Map<string, NodeGroup>();
  steps.forEach((step, order) => {
    const existing = byNode.get(step.node_id);
    if (existing) {
      existing.attempts.push(step);
      if (step.attempt >= existing.latest.attempt) existing.latest = step;
    } else {
      byNode.set(step.node_id, {
        nodeId: step.node_id,
        attempts: [step],
        latest: step,
        order,
        children: [],
      });
    }
  });
  const idToNode = new Map<string, NodeGroup>();
  for (const group of byNode.values()) {
    group.attempts.sort((a, b) => a.attempt - b.attempt);
    for (const a of group.attempts) if (a.id !== null) idToNode.set(a.id, group);
  }
  const roots: NodeGroup[] = [];
  for (const group of byNode.values()) {
    const parentId = group.latest.parent_step_id;
    const parent = parentId === null ? undefined : idToNode.get(parentId);
    if (parent !== undefined && parent !== group) parent.children.push(group);
    else roots.push(group);
  }
  const sortSiblings = (list: NodeGroup[]) => {
    list.sort((a, b) => {
      const ai = a.latest.iteration_index;
      const bi = b.latest.iteration_index;
      if (ai !== null && bi !== null && ai !== bi) return ai - bi;
      return a.order - b.order;
    });
    for (const g of list) sortSiblings(g.children);
  };
  sortSiblings(roots);
  return { roots };
}

function parallelGroups(siblings: NodeGroup[], now: number): Map<NodeGroup, string> {
  const result = new Map<NodeGroup, string>();
  let current: NodeGroup[] = [];
  let end = -Infinity;
  const flush = () => {
    const first = current[0];
    if (current.length > 1 && first)
      for (const g of current) result.set(g, `parallel:${first.nodeId}`);
    current = [];
  };
  for (const g of siblings) {
    const start = g.latest.started_at === null ? null : Date.parse(g.latest.started_at);
    if (start === null) continue;
    const finish = g.latest.finished_at === null ? now : Date.parse(g.latest.finished_at);
    if (current.length > 0 && start < end) {
      current.push(g);
      end = Math.max(end, finish);
    } else {
      flush();
      current = [g];
      end = finish;
    }
  }
  flush();
  return result;
}

export interface RowOptions {
  expanded: ReadonlySet<string>;
  now: number;
}

/** The visible rows, in display order, with a collapsed group's children left out. */
export function buildRows(state: TimelineState, options: RowOptions): TimelineRow[] {
  const { roots } = groupSteps(stepsOf(state));
  const rows: TimelineRow[] = [];
  const walk = (siblings: NodeGroup[], depth: number) => {
    const parallel = parallelGroups(siblings, options.now);
    for (const group of siblings) {
      const key = `node:${group.nodeId}`;
      const expandable = group.attempts.length > 1 || group.children.length > 0;
      const expanded = expandable && options.expanded.has(key);
      rows.push({
        key,
        kind: "node",
        nodeId: group.nodeId,
        depth,
        step: group.latest,
        attemptCount: group.attempts.length,
        childCount: group.children.length,
        childStats: statsOf(group),
        expandable,
        expanded,
        parallelGroup: parallel.get(group) ?? null,
        worstStatus: worstOf(group),
      });
      if (!expanded) continue;
      if (group.attempts.length > 1) {
        for (const attempt of group.attempts) {
          rows.push({
            key: `attempt:${keyOf(group.nodeId, attempt.attempt)}`,
            kind: "attempt",
            nodeId: group.nodeId,
            depth: depth + 1,
            step: attempt,
            attemptCount: 1,
            childCount: 0,
            childStats: null,
            expandable: false,
            expanded: false,
            parallelGroup: null,
            worstStatus: attempt.status,
          });
        }
      }
      walk(group.children, depth + 1);
    }
  };
  walk(roots, 0);
  return rows;
}
