"use client";

import { Activity, SearchX } from "lucide-react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useCallback, useEffect, useRef, useState } from "react";

import { Alert } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { EmptyState } from "@/components/ui/empty-state";
import { Page } from "@/components/ui/page";
import { PageHeader } from "@/components/ui/page-header";
import { SkeletonList } from "@/components/ui/skeleton";
import { Table, TBody, Td, Th, THead, Tr } from "@/components/ui/table";

import { ApiError, listExecutions, listWorkflowNames } from "./api";
import { formatDateTime, formatDuration } from "./components/format";
import { StatusLabel } from "./components/StatusLabel";
import { ExecutionNotFound } from "./ExecutionScreen";
import { escapeText } from "./model/payload";
import { EXECUTION_STATUSES, UUID_RE, type ExecutionInfo } from "./model/schemas";

interface Filters {
  status: string;
  workflowId: string;
}
const NO_FILTERS: Filters = { status: "", workflowId: "" };

export function ExecutionList({ organizationId }: { organizationId: string }) {
  const router = useRouter();
  const valid = UUID_RE.test(organizationId);
  const [filters, setFilters] = useState<Filters>(NO_FILTERS);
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
            ...(current.status ? { status: current.status } : {}),
            ...(current.workflowId ? { workflowId: current.workflowId } : {}),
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

  useEffect(() => {
    if (!valid) return;
    void fetchPage(null, filters, false);
  }, [valid, filters, fetchPage]);

  useEffect(() => {
    if (!valid) return;
    listWorkflowNames(organizationId).then(setNames, () => undefined);
  }, [organizationId, valid]);

  if (!valid) return <ExecutionNotFound organizationId={organizationId} />;

  const filtered = filters.status !== "" || filters.workflowId !== "";
  const workflowOptions = [...names.entries()];

  return (
    <Page width="wide">
      <PageHeader
        title="Executions"
        description="Every run of every workflow, newest first. Open one to see each step, its input and output, and any approvals."
      />

      <div className="flex flex-wrap items-end gap-4 rounded-xl border bg-card p-4 shadow-sm">
        <label className="space-y-1.5 text-sm">
          <span className="block font-medium">Status</span>
          <select
            value={filters.status}
            onChange={(event) => {
              setState("loading");
              setFilters({ ...filters, status: event.target.value });
            }}
            className="select-field"
          >
            <option value="">All</option>
            {EXECUTION_STATUSES.map((s) => (
              <option key={s} value={s}>
                {s.charAt(0) + s.slice(1).toLowerCase().replace("_", " ")}
              </option>
            ))}
          </select>
        </label>
        <label className="space-y-1.5 text-sm">
          <span className="block font-medium">Workflow</span>
          <select
            value={filters.workflowId}
            onChange={(event) => {
              setState("loading");
              setFilters({ ...filters, workflowId: event.target.value });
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
        {filtered && (
          <Button
            variant="ghost"
            size="sm"
            className="mb-0.5"
            onClick={() => {
              setState("loading");
              setFilters(NO_FILTERS);
            }}
          >
            Reset
          </Button>
        )}
      </div>

      {state === "ready" && items.length === 0 ? (
        filtered ? (
          <EmptyState
            icon={SearchX}
            title="No Executions match these filters"
            description="Try another status or workflow, or clear the filters to see every run."
            action={
              <Button
                variant="outline"
                size="sm"
                onClick={() => {
                  setState("loading");
                  setFilters(NO_FILTERS);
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

      {state === "loading" && <SkeletonList rows={4} label="Loading executions" />}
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
