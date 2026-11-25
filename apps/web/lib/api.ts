import type { HealthResponse } from "@agentflow/shared-types";

const API_URL = process.env["API_URL"] ?? "http://localhost:8000";

export async function fetchHealth(): Promise<HealthResponse | null> {
  try {
    const response = await fetch(`${API_URL}/health`, { cache: "no-store" });
    if (!response.ok) return null;
    return (await response.json()) as HealthResponse;
  } catch {
    return null;
  }
}
