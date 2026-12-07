import type { ValidationReport } from "@agentflow/workflow-schema";

import type { ToolDescriptor } from "@/features/editor/model/presets";

/** Browser-side API client. Calls go to the Next.js proxy, which attaches the session cookie. */
export class ApiError extends Error {
  constructor(
    readonly status: number,
    message: string,
    /** The parsed JSON error body (e.g. `{detail, code}`), or null when there was none. */
    readonly body: unknown = null,
  ) {
    super(message);
  }
}

export async function apiFetch<T>(path: string, init: RequestInit = {}): Promise<T> {
  const response = await fetch(`/api/backend${path}`, {
    ...init,
    credentials: "same-origin",
    ...(init.body === undefined ? {} : { headers: { "content-type": "application/json" } }),
  });
  if (!response.ok) {
    let body: unknown = null;
    try {
      body = await response.json();
    } catch {
      // Not JSON: the status alone describes the failure.
    }
    throw new ApiError(response.status, `Request failed (${String(response.status)})`, body);
  }
  return (response.status === 204 ? undefined : await response.json()) as T;
}

export interface Membership {
  organization_id: string;
  organization_name: string;
  role: string;
}

export interface Me {
  user_id: string;
  email: string;
  display_name: string;
  memberships: Membership[];
}

export interface WorkflowSummary {
  id: string;
  project_id: string;
  name: string;
  description: string | null;
  archived_at: string | null;
}

export interface WorkflowVersionSummary {
  id: string;
  workflow_id: string;
  version_number: number;
  created_at: string;
  created_by_id?: string | null;
  /** The author's display name (absent on older API builds). */
  created_by_name?: string | null;
}

export interface WorkflowVersionDto extends WorkflowVersionSummary {
  definition: unknown;
}

export const getMe = () => apiFetch<Me>("/auth/me");

export const listWorkflows = (
  organizationId: string,
  options: { includeArchived?: boolean } = {},
) =>
  apiFetch<WorkflowSummary[]>(
    `/organizations/${organizationId}/workflows${options.includeArchived ? "?include_archived=true" : ""}`,
  );

export const getWorkflow = (organizationId: string, workflowId: string) =>
  apiFetch<WorkflowSummary>(`/organizations/${organizationId}/workflows/${workflowId}`);

/** Delete = archive: it leaves the list and never runs again; past runs stay readable. */
export async function deleteWorkflow(organizationId: string, workflowId: string): Promise<void> {
  await apiFetch<unknown>(`/organizations/${organizationId}/workflows/${workflowId}`, {
    method: "DELETE",
  });
}

/** Undo a delete. 409 when a live workflow took the name meanwhile. */
export const restoreWorkflow = (organizationId: string, workflowId: string) =>
  apiFetch<WorkflowSummary>(`/organizations/${organizationId}/workflows/${workflowId}`, {
    method: "PATCH",
    body: JSON.stringify({ archived: false }),
  });

/** The latest saved version, or null when the workflow has none yet. */
export async function getLatestVersion(
  organizationId: string,
  workflowId: string,
): Promise<WorkflowVersionDto | null> {
  try {
    return await apiFetch<WorkflowVersionDto>(
      `/organizations/${organizationId}/workflows/${workflowId}/versions/latest`,
    );
  } catch (error) {
    if (error instanceof ApiError && error.status === 404) return null;
    throw error;
  }
}

/** Every saved version, oldest first (as the API returns them). */
export const listVersions = (organizationId: string, workflowId: string) =>
  apiFetch<WorkflowVersionSummary[]>(
    `/organizations/${organizationId}/workflows/${workflowId}/versions`,
  );

export const getVersion = (organizationId: string, workflowId: string, versionNumber: number) =>
  apiFetch<WorkflowVersionDto>(
    `/organizations/${organizationId}/workflows/${workflowId}/versions/${String(versionNumber)}`,
  );

export const saveVersion = (organizationId: string, workflowId: string, definition: unknown) =>
  apiFetch<WorkflowVersionDto>(
    `/organizations/${organizationId}/workflows/${workflowId}/versions`,
    {
      method: "POST",
      body: JSON.stringify({ definition }),
    },
  );

export const validateDefinition = (
  organizationId: string,
  workflowId: string,
  definition: unknown,
) =>
  apiFetch<ValidationReport>(`/organizations/${organizationId}/workflows/${workflowId}/validate`, {
    method: "POST",
    body: JSON.stringify({ definition }),
  });

/** The tool catalogue of the organization (ADR-012); the editor derives its Presets from it. */
export const listTools = (organizationId: string) =>
  apiFetch<ToolDescriptor[]>(`/organizations/${organizationId}/tools`);

export async function createWorkflow(
  organizationId: string,
  name: string,
): Promise<WorkflowSummary> {
  const base = `/organizations/${organizationId}`;
  const projects = await apiFetch<{ id: string; name: string }[]>(`${base}/projects`);
  const project =
    projects[0] ??
    (await apiFetch<{ id: string; name: string }>(`${base}/projects`, {
      method: "POST",
      body: JSON.stringify({ name: "General" }),
    }));
  return apiFetch<WorkflowSummary>(`${base}/workflows`, {
    method: "POST",
    body: JSON.stringify({ project_id: project.id, name }),
  });
}

export async function logout(): Promise<void> {
  await fetch("/api/session", { method: "DELETE", credentials: "same-origin" });
}
