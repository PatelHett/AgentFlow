/** Browser-side client for the Agent API (ADR-020). Calls go through the Next.js proxy. */

export type ExecutionMode = "approval" | "autonomous";

export interface AgentLimits {
  max_tool_calls: number;
  max_retries: number;
  timeout_seconds: number;
  delegation_depth: number;
  token_budget: number;
  /** ADR-027: the Step's token pool (every attempt and Evaluator call); absent = not limited. */
  max_tokens?: number;
}

/** The Draft and every Agent Version hold exactly this. */
export interface AgentSettings {
  name: string;
  description: string;
  system_prompt: string;
  provider: string;
  model: string;
  temperature: number;
  allowed_tools: string[];
  limits: AgentLimits;
  execution_mode: ExecutionMode;
  /** ADR-031: set by an Owner or Admin through the API; the form keeps it when saving. */
  private_egress_override?: boolean;
  /** ADR-025: pinned Agent Version ids this Agent may call as Tools `agent.<name>`. */
  delegates: string[];
}

export interface AgentDto {
  id: string;
  name: string;
  description: string;
  status: "active" | "archived";
  /** Sent back as If-Match when saving the Draft. */
  revision: number;
  draft: AgentSettings;
  latest_version: number | null;
  created_at: string;
  updated_at: string;
  /** ADR-030: "imported, review before running"; cleared by a confirmed publish. */
  imported_unreviewed?: boolean;
  source?: string | null;
}

export interface AgentVersionDto {
  id: string;
  agent_id: string;
  version: number;
  config: AgentSettings;
  published_by_id: string | null;
  change_note: string | null;
  created_at: string;
  /** Unified diff of the system prompt against the previous version (null for version 1). */
  prompt_diff: string | null;
  /** Publish-time warnings, e.g. `DELEGATE_TOOL_NOT_GRANTED: <agent> uses <tool>`. */
  warnings?: string[];
}

export interface ToolDto {
  name: string;
  description: string;
  /** The organization-level Grant. */
  enabled: boolean;
  requires_approval: boolean;
  /** Sends, writes or deletes: the backend always requires an approved Approval for it. */
  sensitive: boolean;
  side_effects: string;
}

export interface WouldHaveCalled {
  tool: string;
  arguments: Record<string, unknown>;
}

export interface PlaygroundResult {
  execution_id: string;
  status: "COMPLETED" | "FAILED";
  output: Record<string, unknown> | null;
  error: string | null;
  error_type: string | null;
  tool_calls: { tool: string; outcome: string; executed: boolean }[];
  would_have_called: WouldHaveCalled[];
}

/** A failed call, with the machine-readable parts the API sends (never prompt content). */
export class AgentApiError extends Error {
  constructor(
    readonly status: number,
    readonly code: string | null,
    readonly tools: string[],
    message: string,
  ) {
    super(message);
  }
}

async function call<T>(path: string, init: RequestInit = {}): Promise<T> {
  const response = await fetch(`/api/backend${path}`, {
    ...init,
    credentials: "same-origin",
    headers: {
      ...(init.body === undefined ? {} : { "content-type": "application/json" }),
      ...(init.headers as Record<string, string> | undefined),
    },
  });
  if (!response.ok) {
    const body = (await response.json().catch(() => ({}))) as {
      detail?: unknown;
      code?: unknown;
      tools?: unknown;
    };
    throw new AgentApiError(
      response.status,
      typeof body.code === "string" ? body.code : null,
      Array.isArray(body.tools) ? body.tools.filter((t): t is string => typeof t === "string") : [],
      typeof body.detail === "string" ? body.detail : `Request failed (${String(response.status)})`,
    );
  }
  return (response.status === 204 ? undefined : await response.json()) as T;
}

const base = (organizationId: string) => `/organizations/${organizationId}/agents`;

export const listAgents = (organizationId: string, includeArchived = false) =>
  call<AgentDto[]>(`${base(organizationId)}?include_archived=${String(includeArchived)}`);

export const getAgent = (organizationId: string, agentId: string) =>
  call<AgentDto>(`${base(organizationId)}/${agentId}`);

export const createAgent = (organizationId: string, settings: AgentSettings) =>
  call<AgentDto>(base(organizationId), { method: "POST", body: JSON.stringify(settings) });

export const saveDraft = (
  organizationId: string,
  agentId: string,
  settings: AgentSettings,
  revision: number,
) =>
  call<AgentDto>(`${base(organizationId)}/${agentId}/draft`, {
    method: "PATCH",
    headers: { "if-match": String(revision) },
    body: JSON.stringify(settings),
  });

export const publishAgent = (
  organizationId: string,
  agentId: string,
  changeNote: string | null,
  confirmPromptReviewed = false,
) =>
  call<AgentVersionDto>(`${base(organizationId)}/${agentId}/publish`, {
    method: "POST",
    body: JSON.stringify({
      change_note: changeNote,
      ...(confirmPromptReviewed ? { confirm_prompt_reviewed: true } : {}),
    }),
  });

export const listVersions = (organizationId: string, agentId: string) =>
  call<AgentVersionDto[]>(`${base(organizationId)}/${agentId}/versions`);

export const restoreVersion = (organizationId: string, agentId: string, version: number) =>
  call<AgentDto>(`${base(organizationId)}/${agentId}/versions/${String(version)}/restore`, {
    method: "POST",
  });

export const archiveAgent = (organizationId: string, agentId: string) =>
  call<AgentDto>(`${base(organizationId)}/${agentId}/archive`, { method: "POST" });

export const runPlayground = (organizationId: string, agentId: string, input: string) =>
  call<PlaygroundResult>(`${base(organizationId)}/${agentId}/playground`, {
    method: "POST",
    body: JSON.stringify({ input }),
  });

export const listTools = (organizationId: string) =>
  call<ToolDto[]>(`/organizations/${organizationId}/tools`);

/** Published Agent Versions this Agent could delegate to: the latest version of every other
 * active Agent (ADR-025: delegates are pinned by Agent Version id). */
export async function listDelegateOptions(
  organizationId: string,
  excludeAgentId: string,
): Promise<{ versionId: string; agentName: string; version: number }[]> {
  const agents = await listAgents(organizationId);
  const published = agents.filter((a) => a.id !== excludeAgentId && a.latest_version !== null);
  const options = await Promise.all(
    published.map(async (a) => {
      const latest = (await listVersions(organizationId, a.id))[0];
      return latest ? { versionId: latest.id, agentName: a.name, version: latest.version } : null;
    }),
  );
  return options.filter((o): o is NonNullable<typeof o> => o !== null);
}
