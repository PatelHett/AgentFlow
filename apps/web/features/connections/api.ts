/**
 * Browser-side client for personal mailbox connections and the organization's Google app
 * (ADR-033). Calls go through the Next.js proxy, which attaches the session cookie. The Google
 * client secret is write-only: it is sent when saving and never comes back; responses only say
 * whether one is saved.
 */
export interface Connection {
  id: string;
  provider: string;
  /** The connected account, e.g. the Gmail address. */
  external_account_id: string;
  status: "active" | "expired" | "revoked" | "error";
  connected_by_id: string;
  /** True when the signed-in person owns it. Only the owner can ever use it. */
  mine: boolean;
  /** Shown to Admins and Owners only. */
  owner_email: string | null;
  last_checked_at: string | null;
  created_at: string;
}

export interface GoogleAppStatus {
  configured: boolean;
  source: "organization" | "environment" | "none";
  can_manage: boolean;
  has_secret: boolean;
  client_id: string | null;
  public_base_url: string | null;
  redirect_uri: string | null;
  updated_at: string | null;
}

export interface GoogleAppInput {
  client_id: string;
  client_secret?: string; // omitted when unchanged
  public_base_url: string;
}

export class ConnectionsApiError extends Error {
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
    throw new ConnectionsApiError(
      response.status,
      detail || `Request failed (${String(response.status)})`,
    );
  }
  return (response.status === 204 ? undefined : await response.json()) as T;
}

export interface ConnectionsApi {
  /** The caller's own connections. */
  mine: (organizationId: string) => Promise<Connection[]>;
  /** Everyone's connections: Admins and Owners only (others get just their own). */
  all: (organizationId: string) => Promise<Connection[]>;
  /** Start connecting Gmail: the provider's consent URL to send the browser to. */
  startConnect: (organizationId: string, reauthorize?: string) => Promise<string>;
  /** Disconnect one's own, or (Admin/Owner) revoke anyone's. */
  disconnect: (organizationId: string, connectionId: string) => Promise<void>;
  googleApp: (organizationId: string) => Promise<GoogleAppStatus>;
  saveGoogleApp: (organizationId: string, input: GoogleAppInput) => Promise<GoogleAppStatus>;
  removeGoogleApp: (organizationId: string) => Promise<void>;
}

const base = (organizationId: string) =>
  `/api/backend/organizations/${organizationId}/integrations`;

export const connectionsApi: ConnectionsApi = {
  mine: (org) => call(`${base(org)}?mine=true`),
  all: (org) => call(base(org)),
  startConnect: async (org, reauthorize) => {
    const started = await call<{ authorization_url: string }>("/api/integrations/gmail/connect", {
      method: "POST",
      body: JSON.stringify({ organization_id: org, ...(reauthorize ? { reauthorize } : {}) }),
    });
    return started.authorization_url;
  },
  disconnect: (org, id) => call(`${base(org)}/${id}`, { method: "DELETE" }),
  googleApp: (org) => call(`${base(org)}/google-app`),
  saveGoogleApp: (org, input) =>
    call(`${base(org)}/google-app`, { method: "PUT", body: JSON.stringify(input) }),
  removeGoogleApp: (org) => call(`${base(org)}/google-app`, { method: "DELETE" }),
};

/** Why a callback redirect failed, in words a person can act on (codes come from the BFF). */
export const CONNECT_ERRORS: Record<string, string> = {
  access_denied: "Google did not give access. You can try again and tick the Gmail permission.",
  plan_limit: "Your plan's limit of connected accounts is reached. Ask an Admin.",
  not_configured: "The Google app is not configured yet. Ask an Admin to set it up.",
  reconnect_required: "This connection must be reconnected.",
  rate_limited: "Too many attempts. Wait a minute and try again.",
  unreachable: "The server could not be reached. Try again.",
  invalid_authorization: "The sign-in expired or was not started here. Click Connect Gmail again.",
};
