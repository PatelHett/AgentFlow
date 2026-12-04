"use client";

import type { WorkflowGraph } from "@agentflow/workflow-schema";
import { useEffect, useState } from "react";

import { getRunDefinition } from "../api";

export type RunDefinition =
  { state: "loading" } | { state: "error" } | { state: "ready"; graph: WorkflowGraph };

/**
 * The definition of the workflow version one run used. Loading while an id is still null (the
 * run is not loaded yet); an error when the run has an empty id.
 */
export function useRunDefinition(
  organizationId: string,
  workflowId: string | null,
  versionId: string | null,
): RunDefinition {
  const key = workflowId && versionId ? `${workflowId}/${versionId}` : null;
  const [result, setResult] = useState<{ key: string; value: RunDefinition } | null>(null);

  useEffect(() => {
    if (key === null || workflowId === null || versionId === null) return;
    const guard = { cancelled: false };
    getRunDefinition(organizationId, workflowId, versionId).then(
      (graph) => {
        if (!guard.cancelled) setResult({ key, value: { state: "ready", graph } });
      },
      () => {
        if (!guard.cancelled) setResult({ key, value: { state: "error" } });
      },
    );
    return () => {
      guard.cancelled = true;
    };
  }, [organizationId, workflowId, versionId, key]);

  // The run is known but names no workflow version: there is nothing to draw.
  if (workflowId === "" || versionId === "") return { state: "error" };
  return result !== null && result.key === key ? result.value : { state: "loading" };
}
