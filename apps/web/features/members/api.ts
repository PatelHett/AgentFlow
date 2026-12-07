/**
 * Browser-side client for an organization's members and invitations. Calls go through the Next.js
 * proxy, which attaches the session cookie.
 */
export interface Member {
  user_id: string;
  email: string;
  display_name: string;
  role: string;
  joined_at: string;
}

export interface Invitation {
  id: string;
  email: string;
  role: string;
  expires_at: string;
}

/** Returned once, at creation: the only time the token can be read. */
export interface CreatedInvitation extends Invitation {
  token: string;
}

export type InviteRole = "admin" | "editor" | "viewer";

export class MembersApiError extends Error {
  constructor(
    readonly status: number,
    message: string,
    /** A machine-readable reason, e.g. `last_owner` or `already_member`, when the API gives one. */
    readonly code: string | null = null,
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
    const body = (await response.json().catch(() => null)) as {
      detail?: unknown;
      code?: unknown;
    } | null;
    const detail = typeof body?.detail === "string" ? body.detail : "";
    const code = typeof body?.code === "string" ? body.code : null;
    throw new MembersApiError(
      response.status,
      detail || `Request failed (${String(response.status)})`,
      code,
    );
  }
  return (response.status === 204 ? undefined : await response.json()) as T;
}

export interface MembersApi {
  listMembers: (organizationId: string) => Promise<Member[]>;
  listInvitations: (organizationId: string) => Promise<Invitation[]>;
  invite: (organizationId: string, email: string, role: InviteRole) => Promise<CreatedInvitation>;
  revokeInvitation: (organizationId: string, invitationId: string) => Promise<void>;
  changeRole: (organizationId: string, userId: string, role: string) => Promise<void>;
  removeMember: (organizationId: string, userId: string) => Promise<void>;
}

const base = (organizationId: string) => `/api/backend/organizations/${organizationId}`;

export const membersApi: MembersApi = {
  listMembers: (org) => call(`${base(org)}/members`),
  listInvitations: (org) => call(`${base(org)}/invitations`),
  invite: (org, email, role) =>
    call(`${base(org)}/invitations`, { method: "POST", body: JSON.stringify({ email, role }) }),
  revokeInvitation: (org, id) => call(`${base(org)}/invitations/${id}`, { method: "DELETE" }),
  changeRole: (org, userId, role) =>
    call(`${base(org)}/members/${userId}`, { method: "PATCH", body: JSON.stringify({ role }) }),
  removeMember: (org, userId) => call(`${base(org)}/members/${userId}`, { method: "DELETE" }),
};

/** Redeem an invitation for the signed-in user. */
export const acceptInvitation = (token: string) =>
  call<{ organization_id: string; role: string }>("/api/backend/invitations/accept", {
    method: "POST",
    body: JSON.stringify({ token }),
  });
