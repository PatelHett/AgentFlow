/** Read-only calls of the Executions UI. Everything goes through the BFF (no token in the page). */
import { apiFetch, ApiError, listWorkflows } from "@/lib/apiClient";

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
  options: { status?: string; workflowId?: string; cursor?: string | null },
): Promise<Page<ExecutionInfo>> {
  const query = new URLSearchParams({ limit: "50" });
  if (options.status) query.set("status", options.status);
  if (options.workflowId) query.set("workflow_id", options.workflowId);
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
  const workflows = await listWorkflows(organizationId);
  return new Map(workflows.map((w) => [w.id, w.name]));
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
