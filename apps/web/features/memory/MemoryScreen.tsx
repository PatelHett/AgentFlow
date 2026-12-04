"use client";

import { Brain, ChevronDown, ChevronRight, ExternalLink, Search } from "lucide-react";
import Link from "next/link";
import { useEffect, useState } from "react";

import { Alert } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { EmptyState } from "@/components/ui/empty-state";
import { Input } from "@/components/ui/input";
import { Skeleton, SkeletonList } from "@/components/ui/skeleton";

import {
  MemoryApiError,
  memoryApi,
  type MemoryApi,
  type MemoryEntry,
  type MemoryEntryDetail,
} from "./api";

export interface MemoryScreenProps {
  organizationId: string;
  role: string;
  userId: string;
  api?: MemoryApi;
}

const ADMIN_ROLES = new Set(["admin", "owner"]);
const SEARCH_THRESHOLD = 5;

function describe(error: unknown): string {
  return error instanceof MemoryApiError ? error.message : "Something went wrong. Try again.";
}

function formatDate(iso: string | null): string {
  return iso ? new Date(iso).toISOString().slice(0, 10) : "never";
}

function formatDateTime(iso: string): string {
  const date = new Date(iso);
  return Number.isNaN(date.getTime())
    ? ""
    : `${date.toISOString().slice(0, 16).replace("T", " ")} UTC`;
}

/** A JSON object or array is indented for reading; anything else is shown exactly as stored. */
export function displayValue(value: string): string {
  try {
    const parsed: unknown = JSON.parse(value);
    return parsed !== null && typeof parsed === "object" ? JSON.stringify(parsed, null, 2) : value;
  } catch {
    return value;
  }
}

type Contents =
  | { state: "loading" }
  | { state: "error"; message: string }
  | { state: "ready"; detail: MemoryEntryDetail };

export function MemoryScreen({ organizationId, role, userId, api = memoryApi }: MemoryScreenProps) {
  const isAdmin = ADMIN_ROLES.has(role);
  const [entries, setEntries] = useState<MemoryEntry[] | null>(null);
  const [enabled, setEnabled] = useState<boolean | null>(null);
  const [error, setError] = useState("");
  const [query, setQuery] = useState("");
  const [open, setOpen] = useState<Set<string>>(new Set());
  const [contents, setContents] = useState<Record<string, Contents>>({});

  useEffect(() => {
    const live = { cancelled: false };
    void (async () => {
      try {
        const page = await api.list(organizationId);
        const settings = await api.settings(organizationId);
        if (live.cancelled) return;
        setEntries(page.items);
        setEnabled(settings.memory_enabled);
      } catch (caught) {
        if (!live.cancelled) setError(describe(caught));
      }
    })();
    return () => {
      live.cancelled = true;
    };
  }, [api, organizationId]);

  async function toggle(next: boolean) {
    setError("");
    try {
      const saved = await api.updateSettings(organizationId, { memory_enabled: next });
      setEnabled(saved.memory_enabled);
    } catch (caught) {
      setError(describe(caught));
    }
  }

  async function remove(entry: MemoryEntry) {
    setError("");
    try {
      await api.remove(organizationId, entry.id);
      setEntries((current) => (current ?? []).filter((e) => e.id !== entry.id));
    } catch (caught) {
      setError(describe(caught));
    }
  }

  async function loadContents(entry: MemoryEntry) {
    setContents((current) => ({ ...current, [entry.id]: { state: "loading" } }));
    try {
      const detail = await api.get(organizationId, entry.id);
      setContents((current) => ({ ...current, [entry.id]: { state: "ready", detail } }));
    } catch (caught) {
      setContents((current) => ({
        ...current,
        [entry.id]: { state: "error", message: describe(caught) },
      }));
    }
  }

  function toggleContents(entry: MemoryEntry) {
    const opening = !open.has(entry.id);
    setOpen((current) => {
      const next = new Set(current);
      if (opening) next.add(entry.id);
      else next.delete(entry.id);
      return next;
    });
    // Fetched once: a value already shown is not requested again.
    if (opening && contents[entry.id]?.state !== "ready") void loadContents(entry);
  }

  const mayDelete = (entry: MemoryEntry) => isAdmin || entry.user_id === userId;

  const needle = query.trim().toLowerCase();
  const shown = (entries ?? []).filter(
    (entry) =>
      !needle ||
      `${entry.namespace}/${entry.key}`.toLowerCase().includes(needle) ||
      (entry.provenance.source_labels ?? []).some((label) => label.toLowerCase().includes(needle)),
  );
  const groups = new Map<string, MemoryEntry[]>();
  for (const entry of shown) {
    groups.set(entry.namespace, [...(groups.get(entry.namespace) ?? []), entry]);
  }

  return (
    <section className="space-y-6">
      <Alert role="note">
        Notes are untrusted data: they are shown to a model only as labelled content, and here only
        as plain text.
      </Alert>

      {enabled !== null && (
        <div className="flex items-center justify-between gap-4 rounded-xl border bg-card p-4 shadow-sm">
          <div className="space-y-0.5">
            <p className="text-sm font-medium">Organization memory</p>
            <p className="text-sm text-muted-foreground">
              When off, Agents neither read nor write notes. Existing notes stay listed.
            </p>
          </div>
          {isAdmin ? (
            <label className="flex shrink-0 cursor-pointer items-center gap-2 text-sm">
              <input
                type="checkbox"
                className="peer sr-only"
                checked={enabled}
                onChange={(event) => void toggle(event.target.checked)}
              />
              <span
                aria-hidden="true"
                className="relative h-5 w-9 rounded-full bg-input transition-colors after:absolute after:left-0.5 after:top-0.5 after:size-4 after:rounded-full after:bg-background after:shadow after:transition-transform peer-checked:bg-emerald-600 peer-checked:after:translate-x-4 peer-focus-visible:ring-2 peer-focus-visible:ring-ring"
              />
              <span className="sr-only">Memory is on for this organization</span>
              <span aria-hidden="true" className="w-6 text-muted-foreground">
                {enabled ? "On" : "Off"}
              </span>
            </label>
          ) : (
            <Badge tone={enabled ? "success" : "neutral"}>
              {enabled
                ? "Memory is on for this organization."
                : "Memory is off for this organization."}
            </Badge>
          )}
        </div>
      )}

      {error && <Alert tone="danger">{error}</Alert>}

      {entries === null && !error && <SkeletonList rows={3} label="Loading memory" />}

      {entries !== null && entries.length === 0 && (
        <EmptyState
          icon={Brain}
          title="Nothing stored"
          description="When an Agent with memory remembers something, the note appears here."
        />
      )}

      {entries !== null && entries.length > SEARCH_THRESHOLD && (
        <div className="relative max-w-sm">
          <Search
            aria-hidden="true"
            className="pointer-events-none absolute left-3 top-1/2 size-4 -translate-y-1/2 text-muted-foreground"
          />
          <Input
            type="search"
            aria-label="Search memory"
            placeholder="Search by namespace, key or label"
            className="pl-9"
            value={query}
            onChange={(event) => {
              setQuery(event.target.value);
            }}
          />
        </div>
      )}

      {entries !== null && entries.length > 0 && shown.length === 0 && (
        <p className="text-sm text-muted-foreground">No note matches &quot;{query}&quot;.</p>
      )}

      {[...groups.entries()].map(([namespace, items]) => (
        <section key={namespace} aria-label={namespace} className="space-y-2">
          <div className="flex items-baseline gap-2">
            <h2 className="font-mono text-sm font-semibold">{namespace}</h2>
            <span className="text-xs text-muted-foreground">
              {items.length === 1 ? "1 note" : `${String(items.length)} notes`}
            </span>
          </div>
          <ul className="divide-y overflow-hidden rounded-xl border bg-card shadow-sm">
            {items.map((entry) => {
              const name = `${entry.namespace}/${entry.key}`;
              const isOpen = open.has(entry.id);
              const loaded = contents[entry.id];
              return (
                <li key={entry.id} aria-label={name} className="space-y-3 p-4">
                  <div className="flex items-start justify-between gap-4">
                    <div className="min-w-0 space-y-1 text-sm">
                      <div className="break-all font-medium">
                        {entry.namespace}/{entry.key}
                      </div>
                      <div className="text-muted-foreground">
                        {entry.scope === "session"
                          ? "this run only"
                          : entry.user_id
                            ? "only you"
                            : "organization-wide"}
                        {" · "}
                        {entry.size} B{" · expires "}
                        {formatDate(entry.expires_at)}
                      </div>
                      <div className="flex flex-wrap gap-1">
                        {(entry.provenance.source_labels ?? []).map((label) => (
                          <Badge key={label}>{label}</Badge>
                        ))}
                      </div>
                    </div>
                    <div className="flex shrink-0 flex-wrap justify-end gap-2">
                      <Button
                        variant="outline"
                        size="sm"
                        aria-expanded={isOpen}
                        onClick={() => {
                          toggleContents(entry);
                        }}
                      >
                        {isOpen ? (
                          <ChevronDown aria-hidden="true" />
                        ) : (
                          <ChevronRight aria-hidden="true" />
                        )}
                        {isOpen ? "Hide contents" : "Show contents"}
                      </Button>
                      {mayDelete(entry) && (
                        <Button
                          variant="ghost"
                          size="sm"
                          aria-label={`Delete ${entry.namespace}/${entry.key}`}
                          onClick={() => void remove(entry)}
                        >
                          Delete
                        </Button>
                      )}
                    </div>
                  </div>

                  {isOpen && loaded?.state === "loading" && (
                    <div aria-busy="true" className="space-y-2 rounded-lg border bg-muted/40 p-3">
                      <span className="sr-only">Loading the contents of {name}</span>
                      <Skeleton className="h-3 w-3/4" />
                      <Skeleton className="h-3 w-1/2" />
                      <Skeleton className="h-3 w-2/3" />
                    </div>
                  )}
                  {isOpen && loaded?.state === "error" && (
                    <Alert
                      tone="danger"
                      title="The contents could not be loaded"
                      action={
                        <Button
                          size="sm"
                          variant="outline"
                          onClick={() => {
                            void loadContents(entry);
                          }}
                        >
                          Try again
                        </Button>
                      }
                    >
                      {loaded.message}
                    </Alert>
                  )}
                  {isOpen && loaded?.state === "ready" && (
                    <div className="space-y-2">
                      {/* Untrusted: rendered as a text node only, never as markup. */}
                      <pre
                        aria-label={`Contents of ${name}`}
                        className="max-h-80 overflow-auto whitespace-pre-wrap break-words rounded-lg border bg-muted/40 p-3 font-mono text-xs leading-relaxed"
                      >
                        {displayValue(loaded.detail.value)}
                      </pre>
                      <p className="flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-muted-foreground">
                        {typeof loaded.detail.provenance.written_by === "string" && (
                          <span>Written by {loaded.detail.provenance.written_by}</span>
                        )}
                        <span>Updated {formatDateTime(loaded.detail.updated_at)}</span>
                        {loaded.detail.execution_id && (
                          <Link
                            href={`/executions/${organizationId}/${loaded.detail.execution_id}`}
                            className="inline-flex items-center gap-1 font-medium text-foreground underline-offset-2 hover:underline"
                          >
                            View the run that wrote it
                            <ExternalLink aria-hidden="true" className="size-3" />
                          </Link>
                        )}
                      </p>
                    </div>
                  )}
                </li>
              );
            })}
          </ul>
        </section>
      ))}
    </section>
  );
}
