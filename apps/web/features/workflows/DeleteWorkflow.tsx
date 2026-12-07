"use client";

import { Trash2 } from "lucide-react";
import { useRouter } from "next/navigation";
import { useState } from "react";

import { Button } from "@/components/ui/button";
import { ApiError, deleteWorkflow } from "@/lib/apiClient";

function problem(error: unknown): string {
  if (error instanceof ApiError && error.status === 403) {
    return "You are not allowed to delete workflows. Ask an Editor, Admin or Owner.";
  }
  return "The workflow could not be deleted. Try again.";
}

/**
 * "Delete workflow" with an inline confirmation; on success it goes back to the workflows list.
 * Delete archives (ADR note in WorkflowService.delete_workflow): past runs stay readable.
 */
export function DeleteWorkflow({
  organizationId,
  workflowId,
  compact = false,
  remove = deleteWorkflow,
}: {
  organizationId: string;
  workflowId: string;
  /** Icon-only trigger (toolbars). */
  compact?: boolean;
  remove?: (organizationId: string, workflowId: string) => Promise<void>;
}) {
  const router = useRouter();
  const [confirming, setConfirming] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  const confirm = async () => {
    setBusy(true);
    setError("");
    try {
      await remove(organizationId, workflowId);
      router.push("/workflows");
    } catch (caught) {
      setError(problem(caught));
      setBusy(false);
    }
  };

  if (!confirming) {
    return (
      <Button
        variant="outline"
        size={compact ? "icon" : "default"}
        aria-label="Delete workflow"
        title="Delete workflow"
        className="text-destructive hover:bg-destructive/10 hover:text-destructive"
        onClick={() => {
          setConfirming(true);
        }}
      >
        <Trash2 aria-hidden="true" />
        {!compact && "Delete workflow"}
      </Button>
    );
  }
  return (
    <div
      role="group"
      aria-label="Delete this workflow?"
      className="flex flex-wrap items-center gap-2 rounded-lg border border-destructive/30 bg-destructive/5 px-3 py-1.5 text-xs"
    >
      <span>Delete this workflow? It stops running. Past runs stay in Execution history.</span>
      <Button
        size="sm"
        variant="destructive"
        disabled={busy}
        onClick={() => {
          void confirm();
        }}
      >
        Delete
      </Button>
      <Button
        size="sm"
        variant="ghost"
        disabled={busy}
        onClick={() => {
          setConfirming(false);
          setError("");
        }}
      >
        Cancel
      </Button>
      {error && (
        <p role="alert" className="basis-full text-destructive">
          {error}
        </p>
      )}
    </div>
  );
}
