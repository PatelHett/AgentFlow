/** The dashboard's view state, kept in the URL so a view can be shared and reloaded. */
import { UUID_RE } from "@/features/executions/model/schemas";

export const PERIODS = ["today", "7d", "30d", "90d", "custom"] as const;
export type Period = (typeof PERIODS)[number];

export const TABS = ["overview", "workflows", "models", "steps", "failures", "approvals"] as const;
export type Tab = (typeof TABS)[number];

export interface DashboardState {
  period: Period;
  /** YYYY-MM-DD local days, used only when period is "custom"; both ends included. */
  from: string;
  to: string;
  workflowId: string;
  tab: Tab;
}

export const DEFAULT_STATE: DashboardState = {
  period: "7d",
  from: "",
  to: "",
  workflowId: "",
  tab: "overview",
};

const DATE_RE = /^\d{4}-(0[1-9]|1[0-2])-(0[1-9]|[12]\d|3[01])$/;
const DAY_MS = 86_400_000;
export const MAX_DAYS = 400; // the API's longest range

const oneOf = <T extends string>(list: readonly T[], value: string | null): value is T =>
  value !== null && (list as readonly string[]).includes(value);

export function parseState(params: URLSearchParams): DashboardState {
  const period = params.get("period");
  const tab = params.get("tab");
  const from = params.get("from") ?? "";
  const to = params.get("to") ?? "";
  const workflow = params.get("workflow") ?? "";
  const custom = period === "custom";
  return {
    period: oneOf(PERIODS, period) ? period : DEFAULT_STATE.period,
    from: custom && DATE_RE.test(from) ? from : "",
    to: custom && DATE_RE.test(to) ? to : "",
    workflowId: UUID_RE.test(workflow) ? workflow : "",
    tab: oneOf(TABS, tab) ? tab : DEFAULT_STATE.tab,
  };
}

export function stateToQuery(state: DashboardState): string {
  const params = new URLSearchParams();
  if (state.period !== DEFAULT_STATE.period) params.set("period", state.period);
  if (state.period === "custom") {
    if (state.from) params.set("from", state.from);
    if (state.to) params.set("to", state.to);
  }
  if (state.workflowId) params.set("workflow", state.workflowId);
  if (state.tab !== DEFAULT_STATE.tab) params.set("tab", state.tab);
  return params.toString();
}

function localDay(day: string, plusDays = 0): Date {
  const [y, m, d] = day.split("-").map(Number);
  return new Date(y ?? 1970, (m ?? 1) - 1, (d ?? 1) + plusDays);
}

export interface Range {
  from: string; // ISO, inclusive
  to: string; // ISO, exclusive
}

/** The API range of a state, or null when a custom range is incomplete or invalid. */
export function resolveRange(state: DashboardState, now: Date): Range | null {
  switch (state.period) {
    case "today":
      return {
        from: new Date(now.getFullYear(), now.getMonth(), now.getDate()).toISOString(),
        to: now.toISOString(),
      };
    case "7d":
    case "30d":
    case "90d": {
      const days = Number(state.period.slice(0, -1));
      return { from: new Date(now.getTime() - days * DAY_MS).toISOString(), to: now.toISOString() };
    }
    case "custom": {
      if (!state.from || !state.to || state.from > state.to) return null;
      const from = localDay(state.from);
      const to = localDay(state.to, 1);
      if (to.getTime() - from.getTime() > MAX_DAYS * DAY_MS) return null;
      return { from: from.toISOString(), to: to.toISOString() };
    }
  }
}
