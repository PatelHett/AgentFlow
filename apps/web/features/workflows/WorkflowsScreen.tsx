"use client";

import {
  ArchiveRestore,
  ChevronRight,
  LayoutTemplate,
  Plus,
  Search,
  Sparkles,
  Trash2,
  Upload,
  Workflow as WorkflowIcon,
} from "lucide-react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useRef, useState, type SyntheticEvent } from "react";

import { Alert } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { EmptyState } from "@/components/ui/empty-state";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Page } from "@/components/ui/page";
import { PageHeader } from "@/components/ui/page-header";
import { SkeletonList } from "@/components/ui/skeleton";
import { bundlesApi, type BundlesApi } from "@/features/bundles/api";
import { ExportButton } from "@/features/bundles/ExportButton";
import { StatusLabel } from "@/features/executions/components/StatusLabel";
import type { ExecutionStatus } from "@/features/executions/model/schemas";
import { ApiError, type WorkflowSummary } from "@/lib/apiClient";
import { formatRelative } from "@/lib/relativeTime";

export interface LastRun {
  status: ExecutionStatus;
  at: string;
}

export interface WorkflowsApi {
  list: (organizationId: string) => Promise<WorkflowSummary[]>;
  create: (organizationId: string, name: string) => Promise<WorkflowSummary>;
  /** The most recent run of each workflow that has one. A failure only costs the column. */
  lastRuns: (organizationId: string) => Promise<Map<string, LastRun>>;
  /** Delete (archive): it leaves the list and stops running; past runs stay readable. */
  remove: (organizationId: string, workflowId: string) => Promise<void>;
  /** Undo a delete. */
  restore: (organizationId: string, workflowId: string) => Promise<void>;
  /** Deleted (archived) workflows, which Restore brings back. */
  listDeleted: (organizationId: string) => Promise<WorkflowSummary[]>;
}

function deleteProblem(error: unknown): string {
  if (error instanceof ApiError && error.status === 403) {
    return "You are not allowed to delete workflows. Ask an Editor, Admin or Owner.";
  }
  if (error instanceof ApiError && error.status === 404) {
    return "That workflow no longer exists. Reload the page.";
  }
  return "The workflow could not be deleted. Try again.";
}

function restoreProblem(error: unknown): string {
  if (error instanceof ApiError && error.status === 409) {
    return "It cannot be restored: another workflow now uses that name. Rename the live workflow first, then restore this one.";
  }
  return "The workflow could not be restored. Try again.";
}

const SEARCH_THRESHOLD = 5;

export function WorkflowsScreen({
  organizationId,
  api,
  bundles = bundlesApi,
}: {
  organizationId: string;
  api: WorkflowsApi;
  bundles?: BundlesApi;
}) {
  const router = useRouter();
  const [workflows, setWorkflows] = useState<WorkflowSummary[] | null>(null);
  const [runs, setRuns] = useState<Map<string, LastRun>>(new Map());
  const [loadFailed, setLoadFailed] = useState(false);
  const [name, setName] = useState("");
  const [withAssistant, setWithAssistant] = useState(false);
  const [createError, setCreateError] = useState("");
  const [creating, setCreating] = useState(false);
  const [query, setQuery] = useState("");
  const nameInput = useRef<HTMLInputElement>(null);
  const [confirming, setConfirming] = useState<string | null>(null);
  const [deleting, setDeleting] = useState(false);
  const [deleteError, setDeleteError] = useState("");
  const [deleted, setDeleted] = useState<WorkflowSummary | null>(null);
  const [view, setView] = useState<"live" | "deleted">("live");
  const [trash, setTrash] = useState<WorkflowSummary[] | null>(null);
  const [trashFailed, setTrashFailed] = useState(false);
  const [restoring, setRestoring] = useState<string | null>(null);
  const [restored, setRestored] = useState<WorkflowSummary | null>(null);

  const [attempt, setAttempt] = useState(0);
  const retry = () => {
    setLoadFailed(false);
    setAttempt((n) => n + 1);
  };

  useEffect(() => {
    const live = { cancelled: false };
    api.list(organizationId).then(
      (list) => {
        if (!live.cancelled) setWorkflows(list);
      },
      (caught: unknown) => {
        if (live.cancelled) return;
        if (caught instanceof ApiError && caught.status === 401) router.replace("/login");
        else setLoadFailed(true);
      },
    );
    return () => {
      live.cancelled = true;
    };
  }, [api, organizationId, router, attempt]);

  useEffect(() => {
    api.lastRuns(organizationId).then(setRuns, () => undefined);
  }, [api, organizationId]);

  useEffect(() => {
    if (view !== "deleted") return;
    const live = { cancelled: false };
    api.listDeleted(organizationId).then(
      (list) => {
        if (!live.cancelled) setTrash([...list].sort((a, b) => a.name.localeCompare(b.name)));
      },
      () => {
        if (!live.cancelled) setTrashFailed(true);
      },
    );
    return () => {
      live.cancelled = true;
    };
  }, [api, organizationId, view, attempt]);

  const startWithAssistant = () => {
    setWithAssistant(true);
    nameInput.current?.focus();
  };

  const create = async (event: SyntheticEvent) => {
    event.preventDefault();
    if (!name.trim()) return;
    setCreating(true);
    setCreateError("");
    try {
      const workflow = await api.create(organizationId, name.trim());
      router.push(
        `/editor/${organizationId}/${workflow.id}${withAssistant ? "?assistant=open" : ""}`,
      );
    } catch {
      setCreateError(
        "That workflow could not be created. Names must be unique: choose a different name and try again.",
      );
      setCreating(false);
    }
  };

  const remove = async (workflow: WorkflowSummary) => {
    setDeleting(true);
    setDeleteError("");
    try {
      await api.remove(organizationId, workflow.id);
      setWorkflows((list) => list?.filter((w) => w.id !== workflow.id) ?? list);
      setDeleted(workflow);
      setConfirming(null);
    } catch (caught) {
      setDeleteError(deleteProblem(caught));
    } finally {
      setDeleting(false);
    }
  };

  const undo = async (workflow: WorkflowSummary) => {
    setDeleteError("");
    try {
      await api.restore(organizationId, workflow.id);
      setWorkflows((list) =>
        list === null ? list : [...list, workflow].sort((a, b) => a.name.localeCompare(b.name)),
      );
      setDeleted(null);
    } catch (caught) {
      setDeleteError(restoreProblem(caught));
    }
  };

  const restoreDeleted = async (workflow: WorkflowSummary) => {
    setRestoring(workflow.id);
    setDeleteError("");
    setRestored(null);
    try {
      await api.restore(organizationId, workflow.id);
      setTrash((list) => list?.filter((w) => w.id !== workflow.id) ?? list);
      const back = { ...workflow, archived_at: null };
      setWorkflows((list) =>
        list === null ? list : [...list, back].sort((a, b) => a.name.localeCompare(b.name)),
      );
      setRestored(workflow);
    } catch (caught) {
      setDeleteError(restoreProblem(caught));
    } finally {
      setRestoring(null);
    }
  };

  const needle = query.trim().toLowerCase();
  const shown =
    workflows?.filter(
      (w) =>
        !needle ||
        w.name.toLowerCase().includes(needle) ||
        (w.description ?? "").toLowerCase().includes(needle),
    ) ?? [];

  return (
    <Page>
      <PageHeader
        title="Workflows"
        description="Automations that run on demand, on a schedule or from a webhook. Open one to edit it in the visual editor."
        actions={
          <>
            <Button asChild variant="outline">
              <Link href="/import">
                <Upload aria-hidden="true" />
                Import
              </Link>
            </Button>
            <Button asChild variant="outline">
              <Link href="/templates">
                <LayoutTemplate aria-hidden="true" />
                Browse templates
              </Link>
            </Button>
          </>
        }
      />

      <div
        role="group"
        aria-label="Which workflows"
        className="inline-flex rounded-lg border bg-muted/40 p-1"
      >
        {(
          [
            ["live", "Workflows"],
            ["deleted", "Deleted"],
          ] as const
        ).map(([key, text]) => (
          <button
            key={key}
            type="button"
            aria-pressed={view === key}
            onClick={() => {
              setView(key);
              setTrash(null);
              setTrashFailed(false);
              setDeleteError("");
              setRestored(null);
            }}
            className={
              view === key
                ? "rounded-md bg-background px-3 py-1.5 text-sm font-medium shadow-sm ring-1 ring-border"
                : "rounded-md px-3 py-1.5 text-sm text-muted-foreground hover:text-foreground"
            }
          >
            {text}
          </button>
        ))}
      </div>

      {view === "deleted" && (
        <DeletedWorkflows
          workflows={trash}
          failed={trashFailed}
          restoring={restoring}
          restored={restored}
          error={deleteError}
          onRetry={() => {
            setTrash(null);
            setTrashFailed(false);
            setAttempt((n) => n + 1);
          }}
          onRestore={(workflow) => {
            void restoreDeleted(workflow);
          }}
        />
      )}

      {view === "live" && (
        <>
          <Card>
            <form
              onSubmit={(event) => {
                void create(event);
              }}
              className="flex flex-col gap-3 p-4 sm:flex-row sm:items-end"
            >
              <div className="flex-1 space-y-1.5">
                <Label htmlFor="workflow-name">New workflow name</Label>
                <Input
                  id="workflow-name"
                  ref={nameInput}
                  placeholder="For example: Summarize unread mail every morning"
                  value={name}
                  onChange={(event) => {
                    setName(event.target.value);
                  }}
                />
              </div>
              <div className="flex gap-2">
                {withAssistant && (
                  <Button
                    type="button"
                    variant="ghost"
                    onClick={() => {
                      setWithAssistant(false);
                    }}
                  >
                    Cancel
                  </Button>
                )}
                <Button type="submit" disabled={creating || !name.trim()}>
                  {withAssistant ? <Sparkles aria-hidden="true" /> : <Plus aria-hidden="true" />}
                  {withAssistant ? "Create and open assistant" : "Create workflow"}
                </Button>
              </div>
            </form>
            {withAssistant && (
              <p className="-mt-1 px-4 pb-4 text-xs text-muted-foreground">
                Name the workflow, then describe what it should do to the AI assistant in the
                editor.
              </p>
            )}
          </Card>

          {createError && <Alert tone="danger">{createError}</Alert>}
          {deleteError && <Alert tone="danger">{deleteError}</Alert>}
          {deleted && (
            <Alert
              tone="success"
              action={
                <Button
                  size="sm"
                  variant="outline"
                  onClick={() => {
                    void undo(deleted);
                  }}
                >
                  Undo
                </Button>
              }
            >
              Deleted {deleted.name}. It no longer runs; its past runs stay in Execution history.
            </Alert>
          )}

          {loadFailed && (
            <Alert
              tone="danger"
              title="Workflows could not be loaded"
              action={
                <Button
                  size="sm"
                  variant="outline"
                  onClick={() => {
                    retry();
                  }}
                >
                  Try again
                </Button>
              }
            >
              Check your connection. If it keeps happening, the API may be down: see the status
              page.
            </Alert>
          )}

          {workflows === null && !loadFailed && <SkeletonList rows={4} label="Loading workflows" />}

          {workflows !== null && (
            <div className="space-y-3">
              {workflows.length > SEARCH_THRESHOLD && (
                <div className="relative max-w-sm">
                  <Search
                    aria-hidden="true"
                    className="pointer-events-none absolute left-3 top-1/2 size-4 -translate-y-1/2 text-muted-foreground"
                  />
                  <Input
                    type="search"
                    aria-label="Search workflows"
                    placeholder="Search workflows"
                    className="pl-9"
                    value={query}
                    onChange={(event) => {
                      setQuery(event.target.value);
                    }}
                  />
                </div>
              )}
              <ul
                aria-label="Workflows"
                className={
                  workflows.length === 0
                    ? ""
                    : "divide-y overflow-hidden rounded-xl border bg-card shadow-sm"
                }
              >
                {workflows.length === 0 && (
                  <li>
                    <EmptyState
                      icon={WorkflowIcon}
                      title="Create your first workflow"
                      description="Start from a ready-made template, describe what you need to the AI assistant, or name a blank workflow above."
                      action={
                        <>
                          <Button asChild>
                            <Link href="/templates">Create from template</Link>
                          </Button>
                          <Button type="button" variant="outline" onClick={startWithAssistant}>
                            <Sparkles aria-hidden="true" />
                            Build with AI
                          </Button>
                        </>
                      }
                    />
                  </li>
                )}
                {workflows.length > 0 && shown.length === 0 && (
                  <li className="px-5 py-8 text-center text-sm text-muted-foreground">
                    No workflow matches &quot;{query}&quot;.
                  </li>
                )}
                {shown.map((workflow) => {
                  const run = runs.get(workflow.id);
                  return (
                    <li
                      key={workflow.id}
                      className="group flex items-center gap-3 pr-3 transition-colors hover:bg-muted/40"
                    >
                      <Link
                        href={`/editor/${organizationId}/${workflow.id}`}
                        className="flex min-w-0 flex-1 items-center gap-3 py-3.5 pl-4 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring"
                      >
                        <span
                          aria-hidden="true"
                          className="flex size-9 shrink-0 items-center justify-center rounded-lg bg-indigo-500/10 text-indigo-600 dark:text-indigo-400"
                        >
                          <WorkflowIcon className="size-4" />
                        </span>
                        <span className="min-w-0 flex-1">
                          <span className="block truncate text-sm font-medium">
                            {workflow.name}
                          </span>
                          {workflow.description && (
                            <span className="block truncate text-xs text-muted-foreground">
                              {workflow.description}
                            </span>
                          )}
                        </span>
                      </Link>
                      <span className="hidden shrink-0 items-center gap-2 text-xs text-muted-foreground sm:flex">
                        {run ? (
                          <>
                            <StatusLabel status={run.status} />
                            <span>{formatRelative(run.at)}</span>
                          </>
                        ) : (
                          <span>Never run</span>
                        )}
                      </span>
                      {confirming === workflow.id ? (
                        <div
                          role="group"
                          aria-label={`Delete ${workflow.name}?`}
                          className="flex shrink-0 flex-wrap items-center gap-2 rounded-lg border border-destructive/30 bg-destructive/5 px-3 py-1.5"
                        >
                          <span className="text-xs">
                            Delete? It stops running. Past runs stay in Execution history.
                          </span>
                          <Button
                            size="sm"
                            variant="destructive"
                            disabled={deleting}
                            onClick={() => {
                              void remove(workflow);
                            }}
                          >
                            Delete
                          </Button>
                          <Button
                            size="sm"
                            variant="ghost"
                            disabled={deleting}
                            onClick={() => {
                              setConfirming(null);
                            }}
                          >
                            Cancel
                          </Button>
                        </div>
                      ) : (
                        <>
                          <ExportButton
                            organizationId={organizationId}
                            workflowId={workflow.id}
                            name={workflow.name}
                            api={bundles}
                          />
                          <Button
                            size="icon"
                            variant="ghost"
                            aria-label={`Delete ${workflow.name}`}
                            title="Delete workflow"
                            className="text-muted-foreground hover:text-destructive"
                            onClick={() => {
                              setDeleteError("");
                              setConfirming(workflow.id);
                            }}
                          >
                            <Trash2 aria-hidden="true" />
                          </Button>
                        </>
                      )}
                      <ChevronRight
                        aria-hidden="true"
                        className="hidden size-4 shrink-0 text-muted-foreground/60 sm:block"
                      />
                    </li>
                  );
                })}
              </ul>
            </div>
          )}
        </>
      )}
    </Page>
  );
}

function DeletedWorkflows({
  workflows,
  failed,
  restoring,
  restored,
  error,
  onRetry,
  onRestore,
}: {
  workflows: WorkflowSummary[] | null;
  failed: boolean;
  restoring: string | null;
  restored: WorkflowSummary | null;
  error: string;
  onRetry: () => void;
  onRestore: (workflow: WorkflowSummary) => void;
}) {
  return (
    <div className="space-y-3">
      <p className="text-sm text-muted-foreground">
        Deleted workflows do not run. Their past runs stay in Execution history. Restore one to edit
        and run it again.
      </p>
      {error && <Alert tone="danger">{error}</Alert>}
      {restored && (
        <Alert tone="success">Restored {restored.name}. It is back in your workflows.</Alert>
      )}
      {failed && (
        <Alert
          tone="danger"
          title="Deleted workflows could not be loaded"
          action={
            <Button size="sm" variant="outline" onClick={onRetry}>
              Try again
            </Button>
          }
        >
          Check your connection, then try again.
        </Alert>
      )}
      {workflows === null && !failed && <SkeletonList rows={3} label="Loading deleted workflows" />}
      {workflows !== null &&
        (workflows.length === 0 ? (
          <EmptyState
            icon={Trash2}
            title="No deleted workflows"
            description="Workflows you delete appear here, so you can restore them."
          />
        ) : (
          <ul
            aria-label="Deleted workflows"
            className="divide-y overflow-hidden rounded-xl border bg-card shadow-sm"
          >
            {workflows.map((workflow) => (
              <li key={workflow.id} className="flex items-center gap-3 px-4 py-3.5">
                <span
                  aria-hidden="true"
                  className="flex size-9 shrink-0 items-center justify-center rounded-lg bg-muted text-muted-foreground"
                >
                  <WorkflowIcon className="size-4" />
                </span>
                <span className="min-w-0 flex-1">
                  <span className="block truncate text-sm font-medium">{workflow.name}</span>
                  {workflow.archived_at && (
                    <span className="block text-xs text-muted-foreground">
                      Deleted {formatRelative(workflow.archived_at)}
                    </span>
                  )}
                </span>
                <Button
                  size="sm"
                  variant="outline"
                  aria-label={`Restore ${workflow.name}`}
                  disabled={restoring !== null}
                  onClick={() => {
                    onRestore(workflow);
                  }}
                >
                  <ArchiveRestore aria-hidden="true" />
                  Restore
                </Button>
              </li>
            ))}
          </ul>
        ))}
    </div>
  );
}
