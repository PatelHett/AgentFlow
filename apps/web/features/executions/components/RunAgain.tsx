"use client";

import { RotateCw } from "lucide-react";
import { useRouter } from "next/navigation";
import { useEffect, useId, useState } from "react";

import { Button } from "@/components/ui/button";

import { ApiError, isWorkflowArchived, rerunExecution } from "../api";
import type { ExecutionInfo } from "../model/schemas";

export interface RunAgainApi {
  rerun: (organizationId: string, executionId: string) => Promise<{ id: string }>;
  isArchived: (organizationId: string, workflowId: string) => Promise<boolean>;
}

// Wrapped, not referenced: the module may load where these exports are not provided.
const DEFAULT_API: RunAgainApi = {
  rerun: (organizationId, executionId) => rerunExecution(organizationId, executionId),
  isArchived: (organizationId, workflowId) => isWorkflowArchived(organizationId, workflowId),
};

const ARCHIVED = "This workflow was deleted, so it cannot run again.";

function refusal(error: unknown): string {
  if (error instanceof ApiError && error.status === 409) {
    return "This workflow cannot run again: it was deleted or has no saved version.";
  }
  if (error instanceof ApiError && error.status === 403) {
    return "You are not allowed to run this workflow. Ask an Editor, Admin or Owner.";
  }
  if (error instanceof ApiError && error.status === 429) {
    return "Too many runs right now. Try again in a moment.";
  }
  return "The new run could not be started. Try again.";
}

/**
 * "Run again" on the execution page: a new run of the same Workflow Version with the same input,
 * then the page of the new run. Not offered for Playground runs (they have no workflow).
 */
export function RunAgain({
  organizationId,
  execution,
  api = DEFAULT_API,
}: {
  organizationId: string;
  execution: ExecutionInfo;
  api?: RunAgainApi;
}) {
  const router = useRouter();
  const reasonId = useId();
  const [archived, setArchived] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const workflowId = execution.workflow_id;
  const runnable = !execution.playground && workflowId !== "";

  useEffect(() => {
    if (!runnable) return;
    const guard = { cancelled: false };
    api.isArchived(organizationId, workflowId).then(
      (value) => {
        if (!guard.cancelled) setArchived(value);
      },
      () => undefined, // Unknown: the server refuses an archived workflow anyway (409).
    );
    return () => {
      guard.cancelled = true;
    };
  }, [api, organizationId, workflowId, runnable]);

  if (!runnable) return null;

  const start = async () => {
    setBusy(true);
    setError("");
    try {
      const started = await api.rerun(organizationId, execution.id);
      router.push(`/executions/${organizationId}/${started.id}`);
    } catch (caught) {
      if (caught instanceof ApiError && caught.status === 401) {
        router.replace("/login");
        return;
      }
      setError(refusal(caught));
      setBusy(false);
    }
  };

  return (
    <div className="ml-auto flex flex-col items-end gap-1">
      <Button
        size="sm"
        variant="outline"
        disabled={archived || busy}
        aria-describedby={archived ? reasonId : undefined}
        title="Start a new run of the same version with the same input"
        onClick={() => void start()}
      >
        <RotateCw aria-hidden className="mr-1 size-4" />
        {busy ? "Starting…" : "Run again"}
      </Button>
      {archived && (
        <p id={reasonId} className="text-xs text-muted-foreground">
          {ARCHIVED}
        </p>
      )}
      {error && (
        <p role="alert" className="text-xs text-destructive">
          {error}
        </p>
      )}
    </div>
  );
}
