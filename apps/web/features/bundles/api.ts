/** Browser-side client for Workflow export, import (ADR-030) and Templates (ADR-029). */

export interface BundleIssue {
  code: string;
  severity: "error" | "warning";
  message: string;
  node_id?: string;
  agent_key?: string;
  suggested_resolution: string;
}

export interface ImportedAgent {
  key: string;
  agent_id: string;
  name: string;
  status: "draft" | "published";
  imported_unreviewed: boolean;
}

export interface UnboundConnection {
  node_id: string;
  label: string;
  needs: string;
}

export interface ImportResult {
  import_id: string;
  workflow_id: string;
  workflow_name: string;
  status: "awaiting_agents" | "finished";
  agents: ImportedAgent[];
  warnings: BundleIssue[];
  unbound_connections: UnboundConnection[];
  tools_not_granted: string[];
}

export interface FinishResult {
  import_id: string;
  workflow_id: string;
  version_number: number;
  warnings: BundleIssue[];
  unbound_connections: UnboundConnection[];
  tools_not_granted: string[];
}

export interface ProjectDto {
  id: string;
  name: string;
}

export interface AgentPrompt {
  name: string;
  system_prompt: string;
}

export interface TemplateRequires {
  tools: string[];
  connections: string[];
}

export interface TemplateSummary {
  kind: "built-in" | "organization";
  id: string;
  title: string;
  description: string;
  template_version: number | null;
  requires: TemplateRequires;
  published: boolean;
}

export interface TemplateList {
  builtin: TemplateSummary[];
  organization: TemplateSummary[];
}

export interface CloneReport {
  workflow_id: string;
  workflow_name: string;
  version_number: number;
  required_tools: { name: string; registered: boolean; granted: boolean }[];
  items: { kind: "tool_not_granted" | "connection_unbound"; name: string; message: string }[];
  warnings: BundleIssue[];
}

/** A refusal with the typed parts the API sends: a code, paths and issues, never file content. */
export class BundleApiError extends Error {
  constructor(
    readonly status: number,
    readonly code: string | null,
    readonly issues: BundleIssue[],
    readonly paths: string[],
    message: string,
  ) {
    super(message);
  }
}

async function call<T>(path: string, init: RequestInit = {}): Promise<T> {
  const response = await fetch(`/api/backend${path}`, {
    ...init,
    credentials: "same-origin",
    ...(init.body === undefined ? {} : { headers: { "content-type": "application/json" } }),
  });
  if (!response.ok) {
    const body = (await response.json().catch(() => ({}))) as {
      detail?: unknown;
      code?: unknown;
      issues?: unknown;
      paths?: unknown;
    };
    throw new BundleApiError(
      response.status,
      typeof body.code === "string" ? body.code : null,
      Array.isArray(body.issues) ? (body.issues as BundleIssue[]) : [],
      Array.isArray(body.paths) ? body.paths.filter((p): p is string => typeof p === "string") : [],
      typeof body.detail === "string" ? body.detail : `Request failed (${String(response.status)})`,
    );
  }
  return (response.status === 204 ? undefined : await response.json()) as T;
}

const org = (organizationId: string) => `/organizations/${organizationId}`;

export interface BundlesApi {
  listProjects: (organizationId: string) => Promise<ProjectDto[]>;
  importBundle: (organizationId: string, projectId: string, text: string) => Promise<ImportResult>;
  publishImportedAgent: (organizationId: string, agentId: string) => Promise<void>;
  agentPrompt: (organizationId: string, agentId: string) => Promise<AgentPrompt>;
  finishImport: (organizationId: string, importId: string) => Promise<FinishResult>;
  exportWorkflow: (organizationId: string, workflowId: string) => Promise<unknown>;
}

export const bundlesApi: BundlesApi = {
  listProjects: (organizationId) => call<ProjectDto[]>(`${org(organizationId)}/projects`),
  importBundle: (organizationId, projectId, text) =>
    call<ImportResult>(`${org(organizationId)}/projects/${projectId}/imports`, {
      method: "POST",
      body: text,
    }),
  publishImportedAgent: async (organizationId, agentId) => {
    await call(`${org(organizationId)}/agents/${agentId}/publish`, {
      method: "POST",
      body: JSON.stringify({
        change_note: "Imported; prompt reviewed",
        confirm_prompt_reviewed: true,
      }),
    });
  },
  agentPrompt: async (organizationId, agentId) => {
    const agent = await call<{ name: string; draft: { system_prompt: string } }>(
      `${org(organizationId)}/agents/${agentId}`,
    );
    return { name: agent.name, system_prompt: agent.draft.system_prompt };
  },
  finishImport: (organizationId, importId) =>
    call<FinishResult>(`${org(organizationId)}/imports/${importId}/finish`, { method: "POST" }),
  exportWorkflow: (organizationId, workflowId) =>
    call<unknown>(`${org(organizationId)}/workflows/${workflowId}/export`),
};

export interface TemplatesApi {
  list: (organizationId: string) => Promise<TemplateList>;
  listProjects: (organizationId: string) => Promise<ProjectDto[]>;
  cloneBuiltin: (organizationId: string, slug: string, projectId: string) => Promise<CloneReport>;
  cloneOrganization: (
    organizationId: string,
    id: string,
    projectId: string,
  ) => Promise<CloneReport>;
  setPublished: (organizationId: string, id: string, published: boolean) => Promise<void>;
  remove: (organizationId: string, id: string) => Promise<void>;
  create: (
    organizationId: string,
    input: { workflow_id: string; name: string; description: string },
  ) => Promise<void>;
  listWorkflows: (organizationId: string) => Promise<{ id: string; name: string }[]>;
}

export const templatesApi: TemplatesApi = {
  list: (organizationId) => call<TemplateList>(`${org(organizationId)}/templates`),
  listProjects: (organizationId) => call<ProjectDto[]>(`${org(organizationId)}/projects`),
  cloneBuiltin: (organizationId, slug, projectId) =>
    call<CloneReport>(`${org(organizationId)}/templates/builtin/${slug}/clone`, {
      method: "POST",
      body: JSON.stringify({ project_id: projectId }),
    }),
  cloneOrganization: (organizationId, id, projectId) =>
    call<CloneReport>(`${org(organizationId)}/templates/${id}/clone`, {
      method: "POST",
      body: JSON.stringify({ project_id: projectId }),
    }),
  setPublished: async (organizationId, id, published) => {
    await call(`${org(organizationId)}/templates/${id}/${published ? "publish" : "unpublish"}`, {
      method: "POST",
    });
  },
  remove: async (organizationId, id) => {
    await call(`${org(organizationId)}/templates/${id}`, { method: "DELETE" });
  },
  create: async (organizationId, input) => {
    await call(`${org(organizationId)}/templates`, { method: "POST", body: JSON.stringify(input) });
  },
  listWorkflows: (organizationId) =>
    call<{ id: string; name: string }[]>(`${org(organizationId)}/workflows`),
};
