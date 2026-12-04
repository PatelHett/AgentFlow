/** Builders for tests and the e2e fixtures: shapes as the API returns them. */
import type { WorkflowGraph } from "@agentflow/workflow-schema";

import {
  parseEvent,
  parseExecutionDetail,
  type ExecutionDetail,
  type ExecutionEvent,
  type StepInfo,
} from "./schemas";

export const EXECUTION_ID = "11111111-1111-4111-8111-111111111111";
export const ORG_ID = "22222222-2222-4222-8222-222222222222";
const T0 = Date.UTC(2030, 0, 1, 12, 0, 0);
export const at = (seconds: number): string => new Date(T0 + seconds * 1000).toISOString();

let counter = 0;
const uuid = (): string => {
  counter += 1;
  return `00000000-0000-4000-8000-${String(counter).padStart(12, "0")}`;
};

export function rawStep(over: Record<string, unknown> = {}): Record<string, unknown> {
  return {
    id: uuid(),
    node_id: "n",
    attempt: 1,
    status: "COMPLETED",
    error: null,
    failure_reason: null,
    started_at: at(0),
    finished_at: at(1),
    duration_ms: 1000,
    usage: null,
    llm_correlation_ids: [],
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
    ...over,
  };
}

export function step(over: Record<string, unknown> = {}): StepInfo {
  const parsed = parseExecutionDetail({
    ...rawExecution(),
    steps: [rawStep(over)],
  });
  const first = parsed?.steps[0];
  if (!first) throw new Error("bad step fixture");
  return first;
}

export function rawExecution(over: Record<string, unknown> = {}): Record<string, unknown> {
  return {
    id: EXECUTION_ID,
    workflow_id: "33333333-3333-4333-8333-333333333333",
    workflow_version_id: "44444444-4444-4444-8444-444444444444",
    trigger_type: "manual",
    status: "RUNNING",
    failure_reason: null,
    trace_id: "0af7651916cd43dd8448eb211c80319c",
    created_at: at(0),
    started_at: at(0),
    finished_at: null,
    duration_ms: null,
    usage: null,
    playground: false,
    steps: [],
    steps_total: 0,
    last_event_seq: 0,
    ...over,
  };
}

export function detail(
  steps: Record<string, unknown>[] = [],
  over: Record<string, unknown> = {},
): ExecutionDetail {
  const parsed = parseExecutionDetail(rawExecution({ steps, steps_total: steps.length, ...over }));
  if (!parsed) throw new Error("bad execution fixture");
  return parsed;
}

export function stepEvent(
  seq: number,
  node: string,
  status: string,
  seconds: number,
  data: Record<string, unknown> = {},
  attempt = 1,
): ExecutionEvent {
  const event = parseEvent({
    seq,
    execution_id: EXECUTION_ID,
    node_id: node,
    attempt,
    kind: "step.status",
    level: "info",
    message: `step ${node} ${status}`,
    status,
    data: { status, ...data },
    created_at: at(seconds),
  });
  if (!event) throw new Error("bad event fixture");
  return event;
}

export function executionEvent(seq: number, status: string, seconds: number): ExecutionEvent {
  const event = parseEvent({
    seq,
    execution_id: EXECUTION_ID,
    node_id: null,
    attempt: null,
    kind: "execution.status",
    level: "info",
    message: `execution ${status}`,
    status,
    data: { status },
    created_at: at(seconds),
  });
  if (!event) throw new Error("bad event fixture");
  return event;
}

export function logEvent(seq: number, message: string, node: string | null = null): ExecutionEvent {
  const event = parseEvent({
    seq,
    execution_id: EXECUTION_ID,
    node_id: node,
    attempt: node ? 1 : null,
    kind: "log",
    level: "info",
    message,
    status: null,
    data: null,
    created_at: at(seq),
  });
  if (!event) throw new Error("bad event fixture");
  return event;
}

/** A straight-line workflow graph: the first id is a manual trigger, the rest HTTP actions. */
export function linearGraph(ids: string[]): WorkflowGraph {
  const graph = {
    schema_version: "1.0",
    nodes: ids.map((id, i) => ({
      id,
      type: i === 0 ? "trigger.manual" : "action.http",
      category: i === 0 ? "trigger" : "action",
      inputs: [],
      outputs: [],
      metadata: { label: `Node ${id}`, description: null, position: { x: i * 300, y: 0 } },
      config: i === 0 ? {} : { method: "GET", url: "https://example.test" },
    })),
    edges: ids.slice(1).map((id, i) => ({ id: `e${String(i)}`, source: ids[i], target: id })),
  };
  return graph as unknown as WorkflowGraph;
}
