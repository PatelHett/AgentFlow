/** Execution history filters, as kept in the page's query string (shareable, reloadable). */
import { EXECUTION_STATUSES, UUID_RE } from "./schemas";

export const TRIGGER_TYPES = ["manual", "schedule", "webhook", "event", "playground"] as const;

export interface Filters {
  status: string;
  workflowId: string;
  trigger: string;
  /** YYYY-MM-DD, local calendar days; both ends included. */
  from: string;
  to: string;
  /** Matches workflow names and failure reasons only (see the API's ``q``). */
  q: string;
}

export const NO_FILTERS: Filters = {
  status: "",
  workflowId: "",
  trigger: "",
  from: "",
  to: "",
  q: "",
};

/** Query-string key of each filter. */
const KEYS: Record<keyof Filters, string> = {
  status: "status",
  workflowId: "workflow",
  trigger: "trigger",
  from: "from",
  to: "to",
  q: "q",
};

const DATE_RE = /^\d{4}-(0[1-9]|1[0-2])-(0[1-9]|[12]\d|3[01])$/;
export const MAX_SEARCH = 200;

function valid(key: keyof Filters, value: string): boolean {
  switch (key) {
    case "status":
      return (EXECUTION_STATUSES as readonly string[]).includes(value);
    case "workflowId":
      return UUID_RE.test(value);
    case "trigger":
      return (TRIGGER_TYPES as readonly string[]).includes(value);
    case "from":
    case "to":
      return DATE_RE.test(value);
    case "q":
      return value.trim().length > 0 && value.length <= MAX_SEARCH;
  }
}

/** Unknown or malformed values are dropped: a hand-edited link never reaches the API as is. */
export function parseFilters(params: URLSearchParams): Filters {
  const filters = { ...NO_FILTERS };
  for (const key of Object.keys(KEYS) as (keyof Filters)[]) {
    const value = params.get(KEYS[key]) ?? "";
    if (value && valid(key, value)) filters[key] = value;
  }
  return filters;
}

export function filtersToQuery(filters: Filters): string {
  const params = new URLSearchParams();
  for (const key of Object.keys(KEYS) as (keyof Filters)[]) {
    if (filters[key]) params.set(KEYS[key], filters[key]);
  }
  return params.toString();
}

export const isFiltered = (filters: Filters): boolean => filtersToQuery(filters) !== "";

function localMidnight(day: string, plusDays = 0): string {
  const [y, m, d] = day.split("-").map(Number);
  return new Date(y ?? 1970, (m ?? 1) - 1, (d ?? 1) + plusDays).toISOString();
}

export interface ApiFilters {
  status?: string;
  workflowId?: string;
  triggerType?: string;
  createdFrom?: string;
  createdTo?: string;
  q?: string;
}

/** The list call's options: "to" is the day after the chosen day (the API's end is exclusive). */
export function filtersToApi(filters: Filters): ApiFilters {
  const q = filters.q.trim();
  return {
    ...(filters.status ? { status: filters.status } : {}),
    ...(filters.workflowId ? { workflowId: filters.workflowId } : {}),
    ...(filters.trigger ? { triggerType: filters.trigger } : {}),
    ...(filters.from ? { createdFrom: localMidnight(filters.from) } : {}),
    ...(filters.to ? { createdTo: localMidnight(filters.to, 1) } : {}),
    ...(q ? { q } : {}),
  };
}
