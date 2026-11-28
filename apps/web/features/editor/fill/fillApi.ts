import { ApiError, apiFetch } from "@/lib/apiClient";

import type { NodeType } from "../model/catalog";

/** ADR-034 field fill: `POST /organizations/{org}/workflows/suggest-config`. */
export interface SuggestConfigRequest {
  node_type: NodeType;
  node_id: string;
  instruction: string;
  current_config: Record<string, unknown>;
  /** The canvas as it is now, sent even when it does not validate yet. */
  graph: unknown;
}

export interface SuggestConfigResponse {
  config: Record<string, unknown>;
  explanation: string;
  warnings: string[];
}

export const suggestConfig = (organizationId: string, request: SuggestConfigRequest) =>
  apiFetch<SuggestConfigResponse>(`/organizations/${organizationId}/workflows/suggest-config`, {
    method: "POST",
    body: JSON.stringify(request),
  });

export interface FillProblem {
  message: string;
  /** A settings page that fixes the problem, when there is one. */
  link?: { href: string; label: string };
}

/** The sentence shown for a failed Suggest (codes come from the API, never from the model). */
export function fillProblem(error: unknown): FillProblem {
  if (!(error instanceof ApiError)) return { message: "The suggestion failed. Try again." };
  const body = (typeof error.body === "object" && error.body !== null ? error.body : {}) as {
    detail?: unknown;
    code?: unknown;
  };
  if (error.status === 503 && body.code === "PROVIDER_NOT_CONFIGURED") {
    return {
      message: "Add an LLM provider in Settings:",
      link: { href: "/settings/llm-providers", label: "LLM providers" },
    };
  }
  if (error.status === 422 && typeof body.detail === "string" && body.detail !== "") {
    return { message: body.detail };
  }
  if (error.status === 422) {
    return { message: "The suggestion was not usable. Rephrase the description and try again." };
  }
  if (error.status === 403) return { message: "Viewers cannot edit this workflow." };
  if (error.status === 429) {
    return { message: "Rate limited: too many suggestions. Wait a minute and try again." };
  }
  return { message: "The suggestion failed. Try again." };
}
