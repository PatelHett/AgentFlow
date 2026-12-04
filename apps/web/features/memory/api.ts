/**
 * Browser-side client for organization memory (ADR-026). Calls go through the Next.js proxy, which
 * attaches the session cookie. The list never carries a value: only metadata and provenance; one
 * entry's value is read on demand with `get`.
 */
export interface MemoryEntry {
  id: string;
  scope: "session" | "persistent";
  namespace: string;
  key: string;
  size: number;
  user_id: string | null; // null: organization-wide
  execution_id: string | null;
  provenance: { source_labels?: string[]; written_by?: string; [field: string]: unknown };
  expires_at: string | null;
  created_at: string;
  updated_at: string;
}

/** One entry with its value: redacted server-side, and untrusted data to be shown as text only. */
export interface MemoryEntryDetail extends MemoryEntry {
  value: string;
}

export interface MemoryPage {
  items: MemoryEntry[];
  next_cursor: string | null;
}

export interface MemorySettings {
  memory_enabled: boolean;
  retention_days: number;
}

export class MemoryApiError extends Error {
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
    throw new MemoryApiError(
      response.status,
      detail || `Request failed (${String(response.status)})`,
    );
  }
  return (response.status === 204 ? undefined : await response.json()) as T;
}

export interface MemoryApi {
  list: (organizationId: string, cursor?: string) => Promise<MemoryPage>;
  settings: (organizationId: string) => Promise<MemorySettings>;
  updateSettings: (
    organizationId: string,
    changes: Partial<MemorySettings>,
  ) => Promise<MemorySettings>;
  remove: (organizationId: string, entryId: string) => Promise<void>;
  get: (organizationId: string, entryId: string) => Promise<MemoryEntryDetail>;
}

const base = (organizationId: string) => `/api/backend/organizations/${organizationId}/memory`;

export const memoryApi: MemoryApi = {
  list: (org, cursor) =>
    call(`${base(org)}?limit=100${cursor ? `&cursor=${encodeURIComponent(cursor)}` : ""}`),
  settings: (org) => call(`${base(org)}/settings`),
  updateSettings: (org, changes) =>
    call(`${base(org)}/settings`, { method: "PUT", body: JSON.stringify(changes) }),
  remove: (org, id) => call(`${base(org)}/${id}`, { method: "DELETE" }),
  get: (org, id) => call(`${base(org)}/${id}`),
};
