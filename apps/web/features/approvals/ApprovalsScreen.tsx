"use client";

import { Inbox } from "lucide-react";
import Link from "next/link";
import { useEffect, useState } from "react";

import { Alert } from "@/components/ui/alert";
import { Badge, StatusPill, type Tone } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { EmptyState } from "@/components/ui/empty-state";
import { SkeletonList } from "@/components/ui/skeleton";
import { decisionProblem } from "@/features/executions/components/ApprovalActions";
import { PayloadView } from "@/features/executions/components/PayloadView";
import { escapeText, stringifyLimited } from "@/features/executions/model/payload";
import { ApiError } from "@/lib/apiClient";
import { cn } from "@/lib/utils";

import { approvalsInboxApi, type ApprovalItem, type ApprovalsInboxApi, type InboxTab } from "./api";
import { relativeTime } from "./time";

export interface ApprovalsScreenProps {
  organizationId: string;
  role: string;
  api?: ApprovalsInboxApi;
  /** The clock for "5 min ago"; injectable for tests. */
  now?: () => Date;
}

const DECIDERS = new Set(["owner", "admin"]);
const PREVIEW_CHARS = 160;

const STATUS: Record<ApprovalItem["status"], { label: string; tone: Tone }> = {
  pending: { label: "Pending", tone: "warning" },
  approved: { label: "Approved", tone: "success" },
  rejected: { label: "Rejected", tone: "danger" },
  expired: { label: "Expired", tone: "neutral" },
};

function listProblem(error: unknown): string {
  if (error instanceof ApiError && error.status === 403)
    return "Your role cannot see approvals. Ask an Admin or Owner.";
  return "The approvals could not load. Check your connection, then try again.";
}

/** A one-line, plain-text preview of what is asked. Never markup. */
function preview(value: unknown): string {
  const text = escapeText(stringifyLimited(value).replace(/\s+/g, " ").trim());
  return text.length > PREVIEW_CHARS ? `${text.slice(0, PREVIEW_CHARS)}…` : text;
}

/** Everything that waits for a decision, in one place, with the self-approval setting on top. */
export function ApprovalsScreen({
  organizationId,
  role,
  api = approvalsInboxApi,
  now = () => new Date(),
}: ApprovalsScreenProps) {
  const mayDecide = DECIDERS.has(role);
  const [tab, setTab] = useState<InboxTab>("pending");
  const [items, setItems] = useState<ApprovalItem[] | null>(null);
  const [error, setError] = useState("");
  const [attempt, setAttempt] = useState(0);
  const [notice, setNotice] = useState("");

  useEffect(() => {
    const live = { cancelled: false };
    api.list(organizationId, tab).then(
      (loaded) => {
        if (!live.cancelled) setItems(loaded);
      },
      (caught: unknown) => {
        if (!live.cancelled) setError(listProblem(caught));
      },
    );
    return () => {
      live.cancelled = true;
    };
  }, [api, organizationId, tab, attempt]);

  const reload = (next: InboxTab) => {
    setItems(null);
    setError("");
    setNotice("");
    setTab(next);
    setAttempt((n) => n + 1);
  };

  const decided = (item: ApprovalItem, decision: "approve" | "reject") => {
    setItems((current) => (current ?? []).filter((i) => i.id !== item.id));
    const name = item.workflow_name ?? "this run";
    setNotice(
      decision === "approve"
        ? `Approved: ${name}. The run continues.`
        : `Rejected: ${name}. The run stops at this step.`,
    );
  };

  const at = now();

  return (
    <section className="space-y-6">
      <SelfApprovalSetting organizationId={organizationId} mayChange={mayDecide} api={api} />

      <div role="tablist" aria-label="Approvals" className="flex gap-1 border-b">
        {(["pending", "decided"] as const).map((value) => (
          <button
            key={value}
            type="button"
            role="tab"
            aria-selected={tab === value}
            onClick={() => {
              reload(value);
            }}
            className={cn(
              "-mb-px border-b-2 px-3 py-2 text-sm transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring",
              tab === value
                ? "border-indigo-600 font-medium text-foreground"
                : "border-transparent text-muted-foreground hover:text-foreground",
            )}
          >
            {value === "pending" ? "Pending" : "Decided"}
          </button>
        ))}
      </div>

      {!mayDecide && tab === "pending" && !error && (
        <Alert role="note">Only Admins and Owners decide approvals. You can see what waits.</Alert>
      )}

      {notice && <Alert tone="success">{notice}</Alert>}

      {error && (
        <Alert
          tone="danger"
          action={
            <Button
              size="sm"
              variant="outline"
              onClick={() => {
                reload(tab);
              }}
            >
              Try again
            </Button>
          }
        >
          {error}
        </Alert>
      )}

      {items === null && !error && <SkeletonList rows={3} label="Loading approvals" />}

      {items !== null && items.length === 0 && (
        <EmptyState
          icon={Inbox}
          title={tab === "pending" ? "Nothing waits for you" : "No decisions yet"}
          description={
            tab === "pending"
              ? "When a run pauses for a person to approve a step, it appears here."
              : "Approved, rejected and expired requests appear here."
          }
        />
      )}

      {items !== null && items.length > 0 && (
        <ul className="divide-y overflow-hidden rounded-xl border bg-card shadow-sm">
          {items.map((item) => (
            <ApprovalRow
              key={item.id}
              item={item}
              organizationId={organizationId}
              mayDecide={mayDecide && tab === "pending"}
              api={api}
              at={at}
              onDecided={decided}
            />
          ))}
        </ul>
      )}
    </section>
  );
}

function ApprovalRow({
  item,
  organizationId,
  mayDecide,
  api,
  at,
  onDecided,
}: {
  item: ApprovalItem;
  organizationId: string;
  mayDecide: boolean;
  api: ApprovalsInboxApi;
  at: Date;
  onDecided: (item: ApprovalItem, decision: "approve" | "reject") => void;
}) {
  const [open, setOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const name = item.workflow_name ?? "Untitled run";
  const status = STATUS[item.status];

  const decide = async (decision: "approve" | "reject") => {
    setBusy(true);
    setError("");
    try {
      await api.decide(organizationId, item.id, decision);
      onDecided(item, decision);
    } catch (caught) {
      setError(decisionProblem(caught));
      setBusy(false);
    }
  };

  return (
    <li aria-label={`${name}, ${item.node_label ?? item.node_id}`} className="space-y-3 p-4">
      <div className="flex flex-col gap-3 sm:flex-row sm:items-start sm:justify-between">
        <div className="min-w-0 space-y-1 text-sm">
          <div className="flex flex-wrap items-center gap-2">
            <span className="break-words font-medium">{name}</span>
            <StatusPill tone={status.tone}>{status.label}</StatusPill>
          </div>
          <div className="flex flex-wrap items-center gap-x-2 gap-y-1 text-muted-foreground">
            <span>Step</span>
            {item.node_label && <span className="text-foreground">{item.node_label}</span>}
            <code className="font-mono text-xs">{item.node_id}</code>
            <span aria-hidden="true">·</span>
            {item.tool ? (
              <code className="font-mono text-xs">{escapeText(item.tool)}</code>
            ) : (
              <Badge>{item.kind === "gate" ? "Approval step" : item.kind}</Badge>
            )}
          </div>
          <div className="text-muted-foreground">
            Requested {relativeTime(item.created_at, at)}
            {item.status === "pending" ? (
              <> · expires {relativeTime(item.expires_at, at)}</>
            ) : (
              item.decided_at && <> · decided {relativeTime(item.decided_at, at)}</>
            )}
          </div>
        </div>
        <div className="flex shrink-0 flex-wrap items-center gap-2">
          <Button asChild variant="ghost" size="sm">
            <Link href={`/executions/${organizationId}/${item.execution_id}`}>Open run</Link>
          </Button>
          {mayDecide && (
            <>
              <Button size="sm" disabled={busy} onClick={() => void decide("approve")}>
                Approve
              </Button>
              <Button
                size="sm"
                variant="outline"
                disabled={busy}
                onClick={() => void decide("reject")}
              >
                Reject
              </Button>
            </>
          )}
        </div>
      </div>

      <div className="space-y-2">
        <p className="break-all rounded-md bg-muted/50 px-3 py-2 font-mono text-xs text-muted-foreground">
          {preview(item.requested_action)}
        </p>
        <Button
          variant="ghost"
          size="sm"
          className="-ml-2"
          aria-expanded={open}
          onClick={() => {
            setOpen((value) => !value);
          }}
        >
          {open ? "Hide full request" : "Show full request"}
        </Button>
        {open && (
          <PayloadView label="Requested action" value={item.requested_action} bytes={null} />
        )}
      </div>

      {error && (
        <p role="alert" className="text-sm text-destructive">
          {error}
        </p>
      )}
    </li>
  );
}

const SETTING_LABEL = "Let Owners and Admins approve runs they started";
const SETTING_HELP = "Off keeps a second person in the loop.";

/** The organization's `owners_may_self_approve` switch: Owners and Admins change it, others read. */
function SelfApprovalSetting({
  organizationId,
  mayChange,
  api,
}: {
  organizationId: string;
  mayChange: boolean;
  api: ApprovalsInboxApi;
}) {
  const [enabled, setEnabled] = useState<boolean | null>(null);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");

  useEffect(() => {
    const live = { cancelled: false };
    api.settings(organizationId).then(
      (loaded) => {
        if (!live.cancelled) setEnabled(loaded.owners_may_self_approve);
      },
      () => undefined, // the inbox still works without the setting shown
    );
    return () => {
      live.cancelled = true;
    };
  }, [api, organizationId]);

  if (enabled === null) return null;

  const change = async (next: boolean) => {
    setSaving(true);
    setError("");
    try {
      const saved = await api.updateSettings(organizationId, next);
      setEnabled(saved.owners_may_self_approve);
    } catch {
      setError("The setting could not be changed. Try again.");
    } finally {
      setSaving(false);
    }
  };

  return (
    <div className="space-y-2 rounded-xl border bg-card p-4 shadow-sm">
      <div className="flex items-center justify-between gap-4">
        <div className="space-y-0.5">
          <p className="text-sm font-medium">Self-approval</p>
          <p className="text-sm text-muted-foreground">
            {SETTING_LABEL}. {SETTING_HELP}
          </p>
        </div>
        {mayChange ? (
          <label className="flex shrink-0 cursor-pointer items-center gap-2 text-sm">
            <input
              type="checkbox"
              className="peer sr-only"
              checked={enabled}
              disabled={saving}
              aria-label={SETTING_LABEL}
              onChange={(event) => void change(event.target.checked)}
            />
            <span
              aria-hidden="true"
              className="relative h-5 w-9 rounded-full bg-input transition-colors after:absolute after:left-0.5 after:top-0.5 after:size-4 after:rounded-full after:bg-background after:shadow after:transition-transform peer-checked:bg-emerald-600 peer-checked:after:translate-x-4 peer-focus-visible:ring-2 peer-focus-visible:ring-ring"
            />
            <span aria-hidden="true" className="w-6 text-muted-foreground">
              {enabled ? "On" : "Off"}
            </span>
          </label>
        ) : (
          <Badge tone={enabled ? "warning" : "neutral"}>
            {enabled
              ? "Owners and Admins may approve runs they started."
              : "A second person approves every run."}
          </Badge>
        )}
      </div>
      {error && <p className="text-sm text-destructive">{error}</p>}
    </div>
  );
}
