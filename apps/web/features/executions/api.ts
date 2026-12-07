/** Read-only calls of the Executions UI. Everything goes through the BFF (no token in the page). */
import { validateWorkflowGraph, type WorkflowGraph } from "@agentflow/workflow-schema";

import {
  apiFetch,
  ApiError,
  getWorkflow,
  listWorkflows,
  type WorkflowVersionDto,
} from "@/lib/apiClient";

import type { ApiFilters } from "./model/filters";
import {
  parseEvent,
  parseExecutionDetail,
  parseExecutionInfo,
  parsePage,
  parseStepDetail,
  type ExecutionDetail,
  type ExecutionEvent,
  type ExecutionInfo,
  type Page,
  type StepDetail,
} from "./model/schemas";

export { ApiError };

/** The API answered, but with something that is not the documented shape. */
export class UnexpectedResponse extends Error {}

const base = (organizationId: string) => `/organizations/${organizationId}/executions`;

function parsed<T>(value: T | null): T {
  if (value === null) throw new UnexpectedResponse("unexpected response");
  return value;
}

export async function getExecutionDetail(
  organizationId: string,
  executionId: string,
): Promise<ExecutionDetail> {
  return parsed(
    parseExecutionDetail(await apiFetch<unknown>(`${base(organizationId)}/${executionId}`)),
  );
}

export async function getStepDetail(
  organizationId: string,
  executionId: string,
  stepId: string,
): Promise<StepDetail> {
  return parsed(
    parseStepDetail(
      await apiFetch<unknown>(`${base(organizationId)}/${executionId}/steps/${stepId}`),
    ),
  );
}

export interface FullPayload {
  bytes: number;
  data: unknown;
}

export async function getStepPayload(
  organizationId: string,
  executionId: string,
  stepId: string,
  part: "input" | "output" | "error",
): Promise<FullPayload> {
  const raw = await apiFetch<{ bytes?: unknown; data?: unknown }>(
    `${base(organizationId)}/${executionId}/steps/${stepId}/payload?part=${part}`,
  );
  return { bytes: typeof raw.bytes === "number" ? raw.bytes : 0, data: raw.data ?? null };
}

export async function listLogs(
  organizationId: string,
  executionId: string,
  options: { nodeId: string; cursor?: string | null },
): Promise<Page<ExecutionEvent>> {
  const query = new URLSearchParams({ node_id: options.nodeId, limit: "100" });
  if (options.cursor) query.set("cursor", options.cursor);
  return parsed(
    parsePage(
      await apiFetch<unknown>(`${base(organizationId)}/${executionId}/logs?${query.toString()}`),
      parseEvent,
    ),
  );
}

export async function listExecutions(
  organizationId: string,
  options: ApiFilters & { cursor?: string | null },
): Promise<Page<ExecutionInfo>> {
  const query = new URLSearchParams({ limit: "50" });
  if (options.status) query.set("status", options.status);
  if (options.workflowId) query.set("workflow_id", options.workflowId);
  if (options.triggerType) query.set("trigger_type", options.triggerType);
  if (options.createdFrom) query.set("created_from", options.createdFrom);
  if (options.createdTo) query.set("created_to", options.createdTo);
  if (options.q) query.set("q", options.q);
  if (options.cursor) query.set("cursor", options.cursor);
  return parsed(
    parsePage(
      await apiFetch<unknown>(`${base(organizationId)}?${query.toString()}`),
      parseExecutionInfo,
    ),
  );
}

/** Workflow names for display (a failure only costs the names, never the screen). */
export async function listWorkflowNames(organizationId: string): Promise<Map<string, string>> {
  // Deleted workflows too: their past runs stay in the history and still need a name.
  const workflows = await listWorkflows(organizationId, { includeArchived: true });
  return new Map(
    workflows.map((w) => [w.id, w.archived_at === null ? w.name : `${w.name} (deleted)`]),
  );
}

/**
 * Run again: a new execution of the same Workflow Version with the same input. The server uses
 * the stored input (what the API shows is redacted and truncated, so it is never sent back).
 */
export async function rerunExecution(
  organizationId: string,
  executionId: string,
): Promise<{ id: string }> {
  const started = await apiFetch<unknown>(`${base(organizationId)}/${executionId}/rerun`, {
    method: "POST",
  });
  const id = (started as { id?: unknown } | null)?.id;
  if (typeof id !== "string") throw new UnexpectedResponse("unexpected response");
  return { id };
}

/** Whether the workflow was deleted (archived): its runs stay readable but it cannot run. */
export async function isWorkflowArchived(
  organizationId: string,
  workflowId: string,
): Promise<boolean> {
  const workflow = await getWorkflow(organizationId, workflowId);
  return workflow.archived_at !== null;
}

interface VersionSummary {
  id: string;
  version_number: number;
}

// Versions are immutable, so a definition fetched once is good for the rest of the session.
const definitions = new Map<string, Promise<WorkflowGraph>>();

/**
 * The definition of the exact version a run used (not the latest): the version id is mapped to
 * its number through the version list, then that version is fetched and validated as a graph.
 */
export function getRunDefinition(
  organizationId: string,
  workflowId: string,
  versionId: string,
): Promise<WorkflowGraph> {
  const key = `${organizationId}/${workflowId}/${versionId}`;
  const cached = definitions.get(key);
  if (cached !== undefined) return cached;
  const path = `/organizations/${organizationId}/workflows/${workflowId}/versions`;
  const loading = (async () => {
    const list = await apiFetch<unknown>(path);
    const match = Array.isArray(list)
      ? (list as Partial<VersionSummary>[]).find((v) => v.id === versionId)
      : undefined;
    if (match === undefined || typeof match.version_number !== "number") {
      throw new UnexpectedResponse("unknown workflow version");
    }
    const version = await apiFetch<WorkflowVersionDto>(`${path}/${String(match.version_number)}`);
    const parsed = validateWorkflowGraph(version.definition);
    if (!parsed.ok) throw new UnexpectedResponse("the stored definition is not a workflow graph");
    return parsed.graph;
  })();
  definitions.set(key, loading);
  loading.catch(() => definitions.delete(key));
  return loading;
}

/** Open the live stream through the BFF stream route. Only the resume position is sent. */
export function openStream(
  organizationId: string,
  executionId: string,
  lastEventId: number,
  signal: AbortSignal,
): Promise<Response> {
  const query = lastEventId > 0 ? `?last_event_id=${String(lastEventId)}` : "";
  return fetch(`/api/stream/${organizationId}/${executionId}${query}`, {
    credentials: "same-origin",
    cache: "no-store",
    headers: { accept: "text/event-stream" },
    signal,
  });
}
