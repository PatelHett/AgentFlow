"use client";

import { useMemo } from "react";
import { createAgentGateway } from "@/features/agents/editorGateway";
import { EditorScreen } from "./EditorScreen";

/** The editor with the Agents feature connected (ADR-019 + ADR-020). */
export function EditorRoute({
  organizationId,
  workflowId,
}: {
  organizationId: string;
  workflowId: string;
}) {
  const agents = useMemo(() => createAgentGateway(organizationId), [organizationId]);
  return <EditorScreen organizationId={organizationId} workflowId={workflowId} agents={agents} />;
}
