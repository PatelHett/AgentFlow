"use client";

import { Activity, Search, SearchX } from "lucide-react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useCallback, useEffect, useRef, useState } from "react";

import { Alert } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { EmptyState } from "@/components/ui/empty-state";
import { Input } from "@/components/ui/input";
import { Page } from "@/components/ui/page";
import { PageHeader } from "@/components/ui/page-header";
import { SkeletonList } from "@/components/ui/skeleton";
import { Table, TBody, Td, Th, THead, Tr } from "@/components/ui/table";

import { ApiError, listExecutions, listWorkflowNames } from "./api";
import { formatDateTime, formatDuration } from "./components/format";
import { StatusLabel } from "./components/StatusLabel";
import { ExecutionNotFound } from "./ExecutionScreen";
import {
  MAX_SEARCH,
  NO_FILTERS,
  TRIGGER_TYPES,
  filtersToApi,
  filtersToQuery,
  isFiltered,
  parseFilters,
  type Filters,
} from "./model/filters";
import { escapeText } from "./model/payload";
import { EXECUTION_STATUSES, UUID_RE, type ExecutionInfo } from "./model/schemas";

const label = (value: string) =>
  value.charAt(0).toUpperCase() + value.slice(1).toLowerCase().replace("_", " ");

export function ExecutionList({
  organizationId,
  initialQuery = "",
}: {
  organizationId: string;
  /** The page's query string: the filters a shared or reloaded link starts from. */
  initialQuery?: string;
}) {
  const router = useRouter();
  const valid = UUID_RE.test(organizationId);
  const [filters, setFilters] = useState<Filters>(() =>
    parseFilters(new URLSearchParams(initialQuery)),
  );
  const [draft, setDraft] = useState(filters.q);
  const [items, setItems] = useState<ExecutionInfo[]>([]);
  const [cursor, setCursor] = useState<string | null>(null);
  const [state, setState] = useState<"loading" | "ready" | "error">("loading");
  const [names, setNames] = useState<Map<string, string>>(new Map());
  const requestId = useRef(0);

  const fetchPage = useCallback(
    async (next: string | null, current: Filters, append: boolean) => {
      const id = ++requestId.current;
      const load = async (after: string | null, add: boolean): Promise<void> => {
        try {
          const page = await listExecutions(organizationId, {
            ...filtersToApi(current),
            cursor: after,
          });
          if (id !== requestId.current) return;
          setItems((prev) => (add ? [...prev, ...page.items] : page.items));
          setCursor(page.next_cursor);
          setState("ready");
        } catch (error) {
          if (id !== requestId.current) return;
          if (error instanceof ApiError && error.status === 401) {
            router.replace("/login");
          } else if (error instanceof ApiError && error.status === 422 && after !== null) {
            // A rejected cursor is discarded: start again from the first page, keeping the filters.
            await load(null, false);
          } else {
            setState("error");
          }
        }
      };
      await load(next, append);
    },
    [organizationId, router],
  );

  const badRange = filters.from !== "" && filters.to !== "" && filters.from > filters.to;

  useEffect(() => {
    if (!valid || badRange) return;
    void fetchPage(null, filters, false);
  }, [valid, badRange, filters, fetchPage]);

  /** Apply new filters and keep them in the URL, so the view can be shared and reloaded. */
  const apply = (next: Filters) => {
    setState("loading");
    setFilters(next);
    setDraft(next.q);
    const query = filtersToQuery(next);
    router.replace(`/executions/${organizationId}${query ? `?${query}` : ""}`, { scroll: false });
  };

  useEffect(() => {
    if (!valid) return;
    listWorkflowNames(organizationId).then(setNames, () => undefined);
  }, [organizationId, valid]);

  if (!valid) return <ExecutionNotFound organizationId={organizationId} />;

  const filtered = isFiltered(filters);
  const workflowOptions = [...names.entries()];

  return (
    <Page width="wide">
      <PageHeader
        title="Executions"
        description="Every run of every workflow, newest first. Open one to see each step, its input and output, and any approvals."
      />

      <div className="space-y-3 rounded-xl border bg-card p-4 shadow-sm">
        <form
          role="search"
          onSubmit={(event) => {
            event.preventDefault();
            apply({ ...filters, q: draft.trim() });
          }}
          className="space-y-1.5"
        >
          <label htmlFor="execution-search" className="block text-sm font-medium">
            Search
          </label>
          <div className="flex gap-2">
            <div className="relative flex-1">
              <Search
                aria-hidden="true"
                className="pointer-events-none absolute left-3 top-1/2 size-4 -translate-y-1/2 text-muted-foreground"
              />
              <Input
                id="execution-search"
                type="search"
                maxLength={MAX_SEARCH}
                placeholder="Workflow name or failure reason"
                aria-describedby="execution-search-hint"
                className="pl-9"
                value={draft}
                onChange={(event) => {
                  setDraft(event.target.value);
                }}
              />
            </div>
            <Button type="submit" variant="outline">
              Search
            </Button>
          </div>
          <p id="execution-search-hint" className="text-xs text-muted-foreground">
            Searches workflow names and failure reasons only, never run inputs or outputs.
          </p>
        </form>
        <div className="flex flex-wrap items-end gap-4">
          <label className="space-y-1.5 text-sm">
            <span className="block font-medium">Status</span>
            <select
              value={filters.status}
              onChange={(event) => {
                apply({ ...filters, status: event.target.value });
              }}
              className="select-field"
            >
              <option value="">All</option>
              {EXECUTION_STATUSES.map((s) => (
                <option key={s} value={s}>
                  {label(s)}
                </option>
              ))}
            </select>
          </label>
          <label className="space-y-1.5 text-sm">
            <span className="block font-medium">Workflow</span>
            <select
              value={filters.workflowId}
              onChange={(event) => {
                apply({ ...filters, workflowId: event.target.value });
              }}
              className="select-field"
            >
              <option value="">All</option>
              {workflowOptions.map(([id, name]) => (
                <option key={id} value={id}>
                  {escapeText(name)}
                </option>
              ))}
            </select>
          </label>
          <label className="space-y-1.5 text-sm">
            <span className="block font-medium">Trigger</span>
            <select
              value={filters.trigger}
              onChange={(event) => {
                apply({ ...filters, trigger: event.target.value });
              }}
              className="select-field"
            >
              <option value="">All</option>
              {TRIGGER_TYPES.map((t) => (
                <option key={t} value={t}>
                  {label(t)}
                </option>
              ))}
            </select>
          </label>
          <label className="space-y-1.5 text-sm">
            <span className="block font-medium">From</span>
            <Input
              type="date"
              value={filters.from}
              max={filters.to || undefined}
              onChange={(event) => {
                apply({ ...filters, from: event.target.value });
              }}
            />
          </label>
          <label className="space-y-1.5 text-sm">
            <span className="block font-medium">To</span>
            <Input
              type="date"
              value={filters.to}
              min={filters.from || undefined}
              onChange={(event) => {
                apply({ ...filters, to: event.target.value });
              }}
            />
          </label>
          {filtered && (
            <Button
              variant="ghost"
              size="sm"
              className="mb-0.5"
              onClick={() => {
                apply(NO_FILTERS);
              }}
            >
              Reset
            </Button>
          )}
        </div>
      </div>

      {badRange && (
        <Alert tone="warning" title="The dates are the wrong way round">
          The end date is before the start date. Change one of them to see runs.
        </Alert>
      )}

      {badRange ? null : state === "ready" && items.length === 0 ? (
        filtered ? (
          <EmptyState
            icon={SearchX}
            title="No Executions match these filters"
            description="Try other filters or another search, or clear them to see every run."
            action={
              <Button
                variant="outline"
                size="sm"
                onClick={() => {
                  apply(NO_FILTERS);
                }}
              >
                Clear filters
              </Button>
            }
          />
        ) : (
          <EmptyState
            icon={Activity}
            title="No Executions yet"
            description="Executions appear here once a workflow runs: on demand, on a schedule or from a webhook."
            action={
              <Button asChild size="sm">
                <Link href="/workflows">Open your workflows</Link>
              </Button>
            }
          />
        )
      ) : (
        (items.length > 0 || state === "error") && (
          <Table>
            <THead>
              <tr>
                <Th>Status</Th>
                <Th>Workflow</Th>
                <Th>Version</Th>
                <Th>Trigger</Th>
                <Th>Started</Th>
                <Th>Duration</Th>
                <Th>Tokens</Th>
                <Th>
                  <span className="sr-only">Open</span>
                </Th>
              </tr>
            </THead>
            <TBody>
              {items.map((e) => (
                <Tr key={e.id}>
                  <Td>
                    <StatusLabel status={e.status} raw={e.rawStatus} />
                  </Td>
                  <Td className="font-medium">
                    {names.has(e.workflow_id)
                      ? escapeText(names.get(e.workflow_id) ?? "")
                      : e.workflow_id.slice(0, 8)}
                  </Td>
                  <Td className="font-mono text-xs text-muted-foreground">
                    {e.workflow_version_id.slice(0, 8)}
                  </Td>
                  <Td>
                    <span className="inline-flex items-center gap-2">
                      <span>{escapeText(e.trigger_type)}</span>
                      {e.playground && <Badge tone="violet">playground</Badge>}
                    </span>
                  </Td>
                  <Td className="whitespace-nowrap text-muted-foreground">
                    {formatDateTime(e.started_at ?? e.created_at)}
                  </Td>
                  <Td className="whitespace-nowrap tabular-nums">
                    {e.duration_ms === null ? "" : formatDuration(e.duration_ms)}
                  </Td>
                  <Td className="tabular-nums">
                    {e.usage === null ? "" : String(e.usage.total_tokens)}
                  </Td>
                  <Td className="text-right">
                    <Button asChild variant="outline" size="sm">
                      <Link
                        href={`/executions/${organizationId}/${e.id}`}
                        aria-label={`Open Execution ${e.id.slice(0, 8)}`}
                      >
                        Open
                      </Link>
                    </Button>
                  </Td>
                </Tr>
              ))}
            </TBody>
          </Table>
        )
      )}

      {state === "loading" && !badRange && <SkeletonList rows={4} label="Loading executions" />}
      {state === "error" && (
        <Alert
          tone="danger"
          title="The Executions could not be loaded"
          action={
            <Button
              variant="outline"
              size="sm"
              onClick={() => {
                setState("loading");
                void fetchPage(cursor, filters, cursor !== null);
              }}
            >
              Try again
            </Button>
          }
        >
          Check your connection. Runs already shown are kept.
        </Alert>
      )}
      {state === "ready" && cursor !== null && (
        <div className="flex justify-center">
          <Button
            variant="outline"
            onClick={() => {
              setState("loading");
              void fetchPage(cursor, filters, true);
            }}
          >
            Load more
          </Button>
        </div>
      )}
    </Page>
  );
}
