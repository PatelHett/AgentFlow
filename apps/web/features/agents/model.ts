import type { AgentSettings, ToolDto } from "./agentApi";

/** The limits the API enforces at save and again at run time (ADR-020). */
export const LIMIT_MAXIMA = {
  max_tool_calls: 25,
  max_retries: 5,
  timeout_seconds: 600,
  delegation_depth: 2,
  token_budget: 1_000_000,
} as const;

export const MAX_STEP_TOKENS = 5_000_000;
export const MAX_PROMPT_BYTES = 32 * 1024;
export const MAX_TOOLS = 20;
export const MAX_DELEGATES = 10;

export function newSettings(name: string): AgentSettings {
  return {
    name,
    description: "",
    system_prompt: "You are a careful assistant. Follow the task exactly.",
    provider: "openai",
    model: "gpt-4o-mini",
    temperature: 0.2,
    allowed_tools: [],
    limits: {
      max_tool_calls: 5,
      max_retries: 2,
      timeout_seconds: 120,
      delegation_depth: 1,
      token_budget: 50_000,
    },
    execution_mode: "approval",
    delegates: [],
  };
}

export function sameSettings(a: AgentSettings, b: AgentSettings): boolean {
  return JSON.stringify(a) === JSON.stringify(b);
}

/** Problems the form can see before the API does (the API re-checks everything). */
export function draftProblems(settings: AgentSettings): string[] {
  const problems: string[] = [];
  if (settings.name.trim().length === 0 || settings.name.length > 200)
    problems.push("Name must be 1 to 200 characters.");
  if (settings.description.length > 2000)
    problems.push("Description is limited to 2,000 characters.");
  if (settings.system_prompt.trim().length === 0) problems.push("The system prompt is required.");
  if (new TextEncoder().encode(settings.system_prompt).length > MAX_PROMPT_BYTES)
    problems.push("The system prompt is limited to 32 KiB.");
  if (settings.temperature < 0 || settings.temperature > 2)
    problems.push("Temperature must be between 0.0 and 2.0.");
  if (settings.allowed_tools.length > MAX_TOOLS) problems.push("At most 20 Tools per Agent.");
  if (settings.delegates.length > MAX_DELEGATES) problems.push("At most 10 delegates per Agent.");
  for (const [key, max] of Object.entries(LIMIT_MAXIMA)) {
    const value = settings.limits[key as keyof typeof LIMIT_MAXIMA];
    if (!Number.isInteger(value) || value < 0 || value > max)
      problems.push(`${key.replaceAll("_", " ")} must be a whole number from 0 to ${String(max)}.`);
  }
  const tokens = settings.limits.max_tokens;
  // The API sends null for "not set"; only a number is checked.
  if (
    typeof tokens === "number" &&
    (!Number.isInteger(tokens) || tokens < 1 || tokens > MAX_STEP_TOKENS)
  )
    problems.push(`Step token budget must be a whole number from 1 to ${String(MAX_STEP_TOKENS)}.`);
  return problems;
}

const SECRET_PATTERNS = [
  /sk-[A-Za-z0-9_-]{20,}/,
  /AKIA[0-9A-Z]{16}/,
  /-----BEGIN [A-Z ]*PRIVATE KEY-----/,
  /\bbearer\s+[A-Za-z0-9._-]{20,}/i,
  /\b(password|passwd|secret|api[_-]?key|token)\s*[:=]\s*\S{6,}/i,
];

/** System prompts are plain data and may contain no secrets: warn on secret-like strings. */
export function looksLikeSecret(text: string): boolean {
  return SECRET_PATTERNS.some((pattern) => pattern.test(text));
}

/** The selected Tools that send, write or delete (the backend's own definition). */
export function sensitiveSelected(settings: AgentSettings, catalogue: ToolDto[]): string[] {
  const sensitive = new Set(catalogue.filter((t) => t.sensitive).map((t) => t.name));
  return settings.allowed_tools.filter((name) => sensitive.has(name));
}

/** Selected Tools the organization has not granted: publishing is refused until an Admin does. */
export function notGrantedSelected(settings: AgentSettings, catalogue: ToolDto[]): string[] {
  const granted = new Set(catalogue.filter((t) => t.enabled).map((t) => t.name));
  return settings.allowed_tools.filter((name) => !granted.has(name));
}

/** The user-facing sentence for a refused publish (codes come from the API, never from a prompt). */
export function publishMessage(code: string | null, tools: string[], fallback: string): string {
  const list = tools.join(", ");
  switch (code) {
    case "TOOL_NOT_GRANTED":
      return `Not granted to this organization: ${list}. Ask an Admin to enable it.`;
    case "SENSITIVE_TOOL_IN_AUTONOMOUS_MODE":
      return `Autonomous mode cannot use a Sensitive Tool (${list}). Switch to Approval mode or remove it.`;
    case "DUPLICATE_TOOL":
      return `A Tool is listed twice: ${list}.`;
    case "PROVIDER_NOT_CONFIGURED":
      return "The model provider is not configured. Add it under Settings: LLM providers.";
    case "MODEL_MISSING_CAPABILITY":
      return "The model lacks tool calling or structured output.";
    case "REVIEW_CONFIRMATION_REQUIRED":
      return "This Agent was imported. Read its system prompt, then confirm that you did before publishing.";
    case "SEPARATION_CHECK_FAILED":
      return "An Agent cannot hold a private-data Tool and an egress Tool together without an Owner or Admin override.";
    case "DELEGATES_WITH_DEPTH_ZERO":
      return "Delegation depth is 0: raise it to 1 or 2, or remove the delegates.";
    case "DELEGATE_ARCHIVED":
      return "A delegate is archived or gone. Pick another Agent Version.";
    case "DELEGATION_CYCLE":
      return "The delegates lead back to this Agent. Remove the cycle.";
    case "SENSITIVE_DELEGATE_IN_AUTONOMOUS_MODE":
      return `An Autonomous Agent may delegate only to Autonomous Agents without Sensitive Tools (${list}).`;
    default:
      return fallback;
  }
}
