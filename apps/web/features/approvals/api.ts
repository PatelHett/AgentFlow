import { approvalsApi } from "@/features/executions/components/ApprovalActions";
import { apiFetch } from "@/lib/apiClient";

/**
 * One approval request as the inbox shows it (ADR-014). `requested_action` may hold untrusted text
 * (tool arguments, email bodies, model output): render it as plain text only.
 */
export interface ApprovalItem {
  id: string;
  execution_id: string;
  node_id: string;
  node_label: string | null;
  workflow_id: string | null;
  workflow_name: string | null;
  status: "pending" | "approved" | "rejected" | "expired";
  kind: string;
  tool: string | null;
  requested_action: unknown;
  created_at: string;
  expires_at: string;
  decided_at: string | null;
}

export type InboxTab = "pending" | "decided";

export interface ApprovalSettings {
  owners_may_self_approve: boolean;
}

export interface ApprovalsInboxApi {
  list: (organizationId: string, status: InboxTab) => Promise<ApprovalItem[]>;
  decide: (organizationId: string, id: string, decision: "approve" | "reject") => Promise<void>;
  settings: (organizationId: string) => Promise<ApprovalSettings>;
  updateSettings: (
    organizationId: string,
    ownersMaySelfApprove: boolean,
  ) => Promise<ApprovalSettings>;
}

const LIMIT = 200;

const listApprovals = async (org: string, status: InboxTab): Promise<ApprovalItem[]> =>
  (
    await apiFetch<{ items: ApprovalItem[] }>(
      `/organizations/${org}/approvals?status=${status}&limit=${String(LIMIT)}`,
    )
  ).items;

export const approvalsInboxApi: ApprovalsInboxApi = {
  list: listApprovals,
  decide: approvalsApi.decide,
  settings: (org) => apiFetch<ApprovalSettings>(`/organizations/${org}/approvals/settings`),
  updateSettings: (org, ownersMaySelfApprove) =>
    apiFetch<ApprovalSettings>(`/organizations/${org}/approvals/settings`, {
      method: "PUT",
      body: JSON.stringify({ owners_may_self_approve: ownersMaySelfApprove }),
    }),
};

/** How many requests wait for a decision (at most the page size, which is plenty for a badge). */
export const countPendingApprovals = async (org: string): Promise<number> =>
  (await listApprovals(org, "pending")).length;
