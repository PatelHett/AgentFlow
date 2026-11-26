"use client";

import { useEffect, useState } from "react";

import { Button } from "@/components/ui/button";

import { MemoryApiError, memoryApi, type MemoryApi, type MemoryEntry } from "./api";

export interface MemoryScreenProps {
  organizationId: string;
  role: string;
  userId: string;
  api?: MemoryApi;
}

const ADMIN_ROLES = new Set(["admin", "owner"]);

function describe(error: unknown): string {
  return error instanceof MemoryApiError ? error.message : "Something went wrong. Try again.";
}

function formatDate(iso: string | null): string {
  return iso ? new Date(iso).toISOString().slice(0, 10) : "never";
}

export function MemoryScreen({ organizationId, role, userId, api = memoryApi }: MemoryScreenProps) {
  const isAdmin = ADMIN_ROLES.has(role);
  const [entries, setEntries] = useState<MemoryEntry[] | null>(null);
  const [enabled, setEnabled] = useState<boolean | null>(null);
  const [error, setError] = useState("");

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

  const mayDelete = (entry: MemoryEntry) => isAdmin || entry.user_id === userId;

  return (
    <section className="space-y-6">
      <p className="text-sm text-muted-foreground">
        Agents can keep short notes between runs. Notes are untrusted data: they are shown to a
        model only as labelled content, and you can delete any note you can see.
      </p>

      {enabled !== null &&
        (isAdmin ? (
          <label className="flex items-center gap-2 text-sm">
            <input
              type="checkbox"
              checked={enabled}
              onChange={(event) => void toggle(event.target.checked)}
            />
            Memory is on for this organization
          </label>
        ) : (
          <p className="text-sm">
            {enabled
              ? "Memory is on for this organization."
              : "Memory is off for this organization."}
          </p>
        ))}

      {error && (
        <p role="alert" className="text-sm text-destructive">
          {error}
        </p>
      )}

      {entries !== null && entries.length === 0 && (
        <p className="text-sm text-muted-foreground">Nothing stored.</p>
      )}

      <ul className="space-y-2">
        {(entries ?? []).map((entry) => (
          <li
            key={entry.id}
            aria-label={`${entry.namespace}/${entry.key}`}
            className="flex items-start justify-between gap-4 rounded-md border p-3"
          >
            <div className="space-y-1 text-sm">
              <div className="font-medium">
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
                  <span key={label} className="rounded bg-muted px-1.5 py-0.5 text-xs">
                    {label}
                  </span>
                ))}
              </div>
            </div>
            {mayDelete(entry) && (
              <Button
                variant="outline"
                size="sm"
                aria-label={`Delete ${entry.namespace}/${entry.key}`}
                onClick={() => void remove(entry)}
              >
                Delete
              </Button>
            )}
          </li>
        ))}
      </ul>
    </section>
  );
}
