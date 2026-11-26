/**
 * Browser-side client for organization LLM providers (ADR-023). Calls go through the Next.js
 * proxy, which attaches the session cookie. The API key is write-only: it is sent when saving and
 * never comes back; responses only say whether a key is saved.
 */
export type ProviderType = "openai_compatible" | "openai" | "ollama" | "mock";

export interface LlmProvider {
  id: string;
  name: string;
  type: ProviderType;
  base_url: string | null;
  default_model: string | null;
  has_key: boolean;
  is_default: boolean;
  enabled: boolean;
}

export interface ProviderPreset {
  id: string;
  label: string;
  type: ProviderType;
  base_url: string | null;
  default_model: string | null;
  needs_key: boolean;
  note: string;
}

export interface ProviderInput {
  name: string;
  type: ProviderType;
  base_url: string | null;
  default_model: string | null;
  api_key?: string; // omitted when unchanged
  is_default: boolean;
  enabled: boolean;
}

export type ProviderChanges = Partial<ProviderInput> & { clear_api_key?: boolean };

export interface TestResult {
  ok: boolean;
  model: string | null;
  latency_ms: number | null;
  error: string | null;
}

/** An API failure with the server's own (key-free) explanation when it gave one. */
export class ProviderApiError extends Error {
  constructor(
    readonly status: number,
    message: string,
  ) {
    super(message);
  }
}

async function call<T>(path: string, init: RequestInit = {}): Promise<T> {
  const response = await fetch(path, {
    ...init,
    credentials: "same-origin",
    ...(init.body === undefined ? {} : { headers: { "content-type": "application/json" } }),
  });
  if (!response.ok) {
    const body = (await response.json().catch(() => null)) as { detail?: unknown } | null;
    const detail = typeof body?.detail === "string" ? body.detail : "";
    throw new ProviderApiError(
      response.status,
      detail || `Request failed (${String(response.status)})`,
    );
  }
  return (response.status === 204 ? undefined : await response.json()) as T;
}

export interface ProvidersApi {
  list: (organizationId: string) => Promise<LlmProvider[]>;
  presets: (organizationId: string) => Promise<ProviderPreset[]>;
  create: (organizationId: string, input: ProviderInput) => Promise<LlmProvider>;
  update: (organizationId: string, id: string, changes: ProviderChanges) => Promise<LlmProvider>;
  remove: (organizationId: string, id: string) => Promise<void>;
  test: (organizationId: string, id: string) => Promise<TestResult>;
}

const base = (organizationId: string) =>
  `/api/backend/organizations/${organizationId}/llm-providers`;

export const providersApi: ProvidersApi = {
  list: (org) => call(base(org)),
  presets: (org) => call(`${base(org)}/presets`),
  create: (org, input) => call(base(org), { method: "POST", body: JSON.stringify(input) }),
  update: (org, id, changes) =>
    call(`${base(org)}/${id}`, { method: "PATCH", body: JSON.stringify(changes) }),
  remove: (org, id) => call(`${base(org)}/${id}`, { method: "DELETE" }),
  test: (org, id) => call(`${base(org)}/${id}/test`, { method: "POST" }),
};
