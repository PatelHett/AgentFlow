import type { ValidationReport, WorkflowGraph } from "@agentflow/workflow-schema";

import { ApiError, apiFetch } from "@/lib/apiClient";

/** ADR-034 contract limits for `history`. */
export const HISTORY_MAX_ITEMS = 20;
export const HISTORY_ITEM_LIMIT = 4000;

export interface ChatTurn {
  role: "user" | "assistant";
  content: string;
}

export interface GenerateRequest {
  description: string;
  /** Earlier turns, oldest first. */
  history: ChatTurn[];
  /** The canvas being refined, or null for an empty canvas. */
  current_graph: WorkflowGraph | null;
}

export interface WorkflowProposal {
  /** Untrusted model output: validated by the API, applied to the canvas only on request. */
  graph: unknown;
  explanations: { node_id: string; explanation: string }[];
  warnings: { kind: string; message: string }[];
  clarification_questions: string[];
  validation: ValidationReport;
  reply?: string;
}

/** The newest turns that fit the contract, oldest first, each trimmed. */
export function buildHistory(turns: readonly ChatTurn[]): ChatTurn[] {
  return turns.slice(-HISTORY_MAX_ITEMS).map((turn) => ({
    role: turn.role,
    content: turn.content.slice(0, HISTORY_ITEM_LIMIT),
  }));
}

/** `POST /organizations/{org}/workflows/generate` (ADR-009, extended by ADR-034). */
export const generateWorkflow = (organizationId: string, request: GenerateRequest) =>
  apiFetch<WorkflowProposal>(`/organizations/${organizationId}/workflows/generate`, {
    method: "POST",
    body: JSON.stringify(request),
  });

export interface ChatError {
  message: string;
  link?: { href: string; label: string };
}

export function describeChatError(error: unknown): ChatError {
  const status = error instanceof ApiError ? error.status : null;
  if (status === 503) {
    return {
      message:
        "The assistant needs a language model. Add an LLM provider in Settings: LLM providers.",
      link: { href: "/settings/llm-providers", label: "Open LLM providers" },
    };
  }
  if (status === 403) {
    return { message: "Viewers cannot use the AI assistant. Ask an editor or admin for access." };
  }
  if (status === 429) {
    return { message: "Too many requests to the assistant. Wait a minute, then try again." };
  }
  return { message: "The assistant could not answer. Try again." };
}
