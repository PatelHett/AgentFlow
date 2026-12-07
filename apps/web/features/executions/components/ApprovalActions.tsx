"use client";

import { useEffect, useState } from "react";

import { Button } from "@/components/ui/button";
import { apiFetch, ApiError } from "@/lib/apiClient";

import { escapeText } from "../model/payload";

import { PayloadView } from "./PayloadView";

/** One pending approval request (ADR-014). `requested_action` may hold untrusted text. */
export interface PendingApproval {
  id: string;
  execution_id: string;
  node_id: string;
  kind: string;
  tool: string | null;
  requested_action: unknown;
  expires_at: string;
}

export interface ApprovalsApi {
  pending: (organizationId: string) => Promise<PendingApproval[]>;
  decide: (organizationId: string, id: string, decision: "approve" | "reject") => Promise<void>;
}

export const approvalsApi: ApprovalsApi = {
  pending: async (org) =>
    (
      await apiFetch<{ items: PendingApproval[] }>(
        `/organizations/${org}/approvals?status=pending&limit=200`,
      )
    ).items,
  decide: async (org, id, decision) => {
    await apiFetch(`/organizations/${org}/approvals/${id}/${decision}`, {
      method: "POST",
      body: JSON.stringify({}),
    });
  },
};

const isSeparationOfDuties = (error: ApiError): boolean =>
  typeof error.body === "object" &&
  error.body !== null &&
  (error.body as { code?: unknown }).code === "separation_of_duties";

/** Why a decision failed, in plain words. Shared with the Approvals inbox. */
export function decisionProblem(error: unknown): string {
  if (error instanceof ApiError && error.status === 403 && isSeparationOfDuties(error)) {
    return (
      "Separation of duties: you started this run, so another Admin or Owner must approve it. " +
      "An Owner or Admin can let people approve their own runs in the Approvals settings."
    );
  }
  if (error instanceof ApiError && error.status === 403) {
    // Two causes share this 403: the role cannot decide approvals, or (separation of duties) the
    // person who started this run cannot approve it while another Admin or Owner exists.
    return (
      "You cannot decide this one. If you started this run, another Admin or Owner must approve " +
      "it (the person who starts a run cannot approve it). Otherwise your role cannot decide approvals."
    );
  }
  if (error instanceof ApiError && error.status === 409) {
    return "This request was already decided or has expired. Reload the page.";
  }
  return "The decision could not be sent. Try again.";
}

/** Approve or reject the pending request of one waiting Step, right where the Step is shown. */
export function ApprovalActions({
  organizationId,
  executionId,
  nodeId,
  api = approvalsApi,
  onDecided,
}: {
  organizationId: string;
  executionId: string;
  nodeId: string;
  api?: ApprovalsApi;
  onDecided?: () => void;
}) {
  const [request, setRequest] = useState<PendingApproval | null | undefined>(undefined);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [decided, setDecided] = useState<"approve" | "reject" | null>(null);

  useEffect(() => {
    const guard = { cancelled: false };
    api.pending(organizationId).then(
      (items) => {
        if (guard.cancelled) return;
        setRequest(
          items.find((a) => a.execution_id === executionId && a.node_id === nodeId) ?? null,
        );
      },
      (caught: unknown) => {
        if (!guard.cancelled) setError(decisionProblem(caught));
      },
    );
    return () => {
      guard.cancelled = true;
    };
  }, [api, organizationId, executionId, nodeId]);

  const decide = async (decision: "approve" | "reject") => {
    if (!request) return;
    setBusy(true);
    setError("");
    try {
      await api.decide(organizationId, request.id, decision);
      setDecided(decision);
      onDecided?.();
    } catch (caught) {
      setError(decisionProblem(caught));
    } finally {
      setBusy(false);
    }
  };

  return (
    <section
      aria-label="Approval"
      className="space-y-2 rounded-md border border-amber-600/40 bg-amber-600/10 p-3"
    >
      <h4 className="text-sm font-medium">Waiting for your approval</h4>
      {request === undefined && !error && (
        <p className="text-sm text-muted-foreground">Loading the request…</p>
      )}
      {request === null && (
        <p className="text-sm text-muted-foreground">
          No pending approval was found for this step. It may have been decided already.
        </p>
      )}
      {request && (
        <>
          <p className="text-sm">
            {request.kind === "gate" ? "Continue this workflow?" : "Allow this action?"}
            {request.tool && (
              <>
                {" "}
                Tool <code className="font-mono">{escapeText(request.tool)}</code>
              </>
            )}
          </p>
          <PayloadView label="Requested action" value={request.requested_action} bytes={null} />
          {decided ? (
            <p role="status" className="text-sm font-medium">
              {decided === "approve" ? "Approved. The run continues." : "Rejected."}
            </p>
          ) : (
            <div className="flex gap-2">
              <Button size="sm" disabled={busy} onClick={() => void decide("approve")}>
                Approve
              </Button>
              <Button
                size="sm"
                variant="outline"
                disabled={busy}
                onClick={() => void decide("reject")}
              >
                Reject
              </Button>
            </div>
          )}
        </>
      )}
      {error && (
        <p role="alert" className="text-sm text-destructive">
          {error}
        </p>
      )}
    </section>
  );
}
