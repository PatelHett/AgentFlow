"use client";

import { useEffect, useState } from "react";

import { Button } from "@/components/ui/button";

import {
  CONNECT_ERRORS,
  ConnectionsApiError,
  connectionsApi,
  type Connection,
  type ConnectionsApi,
  type GoogleAppStatus,
} from "./api";

export interface ConnectionsScreenProps {
  organizationId: string;
  role: string;
  /** Result of the Google redirect, read from the page's query string. */
  connected?: string | null;
  error?: string | null;
  api?: ConnectionsApi;
  /** Where the browser goes to approve access; replaced in tests. */
  navigate?: (url: string) => void;
}

const STATUS_LABELS: Record<Connection["status"], string> = {
  active: "Active",
  expired: "Expired: reconnect",
  revoked: "Disconnected",
  error: "Problem",
};

function describe(error: unknown): string {
  return error instanceof ConnectionsApiError ? error.message : "Something went wrong. Try again.";
}

const formatDate = (iso: string) => new Date(iso).toISOString().slice(0, 10);

export function ConnectionsScreen({
  organizationId,
  role,
  connected,
  error: redirectError,
  api = connectionsApi,
  navigate = (url) => {
    window.location.assign(url);
  },
}: ConnectionsScreenProps) {
  const canManage = role === "admin" || role === "owner";
  const canConnect = role !== "viewer";
  const [mine, setMine] = useState<Connection[] | null>(null);
  const [everyone, setEveryone] = useState<Connection[] | null>(null);
  const [app, setApp] = useState<GoogleAppStatus | null>(null);
  const [loadError, setLoadError] = useState("");
  const [actionError, setActionError] = useState("");
  const [confirming, setConfirming] = useState<string | null>(null);
  const [connecting, setConnecting] = useState(false);

  const [reloads, setReloads] = useState(0);
  const reload = () => {
    setReloads((n) => n + 1);
  };

  useEffect(() => {
    const guard = { cancelled: false };
    void (async () => {
      try {
        const [own, status] = await Promise.all([
          api.mine(organizationId),
          api.googleApp(organizationId),
        ]);
        const all = canManage ? await api.all(organizationId) : null;
        if (guard.cancelled) return;
        setMine(own.filter((c) => c.status !== "revoked"));
        setApp(status);
        if (all) setEveryone(all.filter((c) => c.status !== "revoked"));
      } catch (caught) {
        if (!guard.cancelled) setLoadError(describe(caught));
      }
    })();
    return () => {
      guard.cancelled = true;
    };
  }, [api, organizationId, canManage, reloads]);

  const connect = async (reauthorize?: string) => {
    setActionError("");
    setConnecting(true);
    try {
      navigate(await api.startConnect(organizationId, reauthorize));
    } catch (caught) {
      setActionError(describe(caught));
      setConnecting(false);
    }
  };

  const disconnect = async (connection: Connection) => {
    setActionError("");
    try {
      await api.disconnect(organizationId, connection.id);
      setConfirming(null);
      reload();
    } catch (caught) {
      setActionError(describe(caught));
    }
  };

  const notConfigured = app !== null && !app.configured;
  const connectDisabled = connecting || notConfigured || !canConnect;

  const banner = "rounded-lg border p-3 text-sm";
  const connectButton = (
    <Button
      disabled={connectDisabled}
      onClick={() => {
        void connect();
      }}
    >
      Connect Gmail
    </Button>
  );

  return (
    <section className="space-y-6">
      <ul className="grid gap-3 text-sm sm:grid-cols-3">
        {[
          ["Personal", "Only you can use your connection. Nobody else, not even an Admin."],
          ["Runs as you", "Your workflows, schedules and webhooks use your mailbox."],
          ["Read-only", "AgentFlow reads mail and never sends it."],
        ].map(([title, text]) => (
          <li key={title} className="rounded-lg border bg-muted/40 p-3">
            <p className="font-medium">{title}</p>
            <p className="mt-0.5 text-muted-foreground">{text}</p>
          </li>
        ))}
      </ul>

      {connected && (
        <p role="status" className={`${banner} border-green-600/40 bg-green-600/10`}>
          Gmail connected.
        </p>
      )}
      {[
        redirectError
          ? (CONNECT_ERRORS[redirectError] ?? "The connection could not be completed. Try again.")
          : "",
        loadError,
        actionError,
      ]
        .filter(Boolean)
        .map((message) => (
          <p
            key={message}
            role="alert"
            className={`${banner} border-destructive/40 bg-destructive/10 text-destructive`}
          >
            {message}
          </p>
        ))}

      <div className="rounded-lg border bg-card shadow-sm">
        <div className="flex items-center justify-between gap-3 border-b p-4">
          <div>
            <h2 className="text-lg font-semibold tracking-tight">My connections</h2>
            <p className="text-sm text-muted-foreground">
              Mailboxes your workflows can read as you.
            </p>
          </div>
          {mine !== null && mine.length > 0 && connectButton}
        </div>

        {mine !== null && (
          <ul aria-label="My connections" className="divide-y">
            {mine.length === 0 && (
              <li className="flex flex-col items-center gap-3 px-4 py-10 text-center">
                <p className="text-sm text-muted-foreground">
                  You have not connected a mailbox yet.
                </p>
                {connectButton}
              </li>
            )}
            {mine.map((connection) => (
              <li
                key={connection.id}
                aria-label={connection.external_account_id}
                className="flex flex-wrap items-center gap-x-4 gap-y-2 p-4"
              >
                <span
                  aria-hidden="true"
                  className="flex h-9 w-9 items-center justify-center rounded-full bg-accent text-sm font-semibold uppercase"
                >
                  {connection.external_account_id.charAt(0)}
                </span>
                <div className="min-w-0 flex-1">
                  <p className="truncate font-medium">{connection.external_account_id}</p>
                  <p className="text-xs text-muted-foreground">
                    Connected {formatDate(connection.created_at)}
                  </p>
                </div>
                <StatusBadge status={connection.status} />
                <div className="flex flex-wrap gap-2">
                  {connection.status !== "active" && (
                    <Button
                      size="sm"
                      variant="outline"
                      disabled={connectDisabled}
                      onClick={() => {
                        void connect(connection.id);
                      }}
                    >
                      Reconnect
                    </Button>
                  )}
                  {confirming === connection.id ? (
                    <>
                      <Button
                        size="sm"
                        variant="destructive"
                        onClick={() => {
                          void disconnect(connection);
                        }}
                      >
                        Confirm disconnect
                      </Button>
                      <Button
                        size="sm"
                        variant="ghost"
                        onClick={() => {
                          setConfirming(null);
                        }}
                      >
                        Cancel
                      </Button>
                    </>
                  ) : (
                    <Button
                      size="sm"
                      variant="ghost"
                      onClick={() => {
                        setConfirming(connection.id);
                      }}
                    >
                      Disconnect
                    </Button>
                  )}
                </div>
              </li>
            ))}
          </ul>
        )}

        {(notConfigured || !canConnect) && (
          <div className="space-y-1 border-t bg-muted/40 p-4 text-sm text-muted-foreground">
            {notConfigured && (
              <p role="note">
                {canManage
                  ? "Gmail cannot be connected until the Google app is configured. Set it up under Settings: Google app."
                  : "Gmail cannot be connected yet: an Admin must configure the organization's Google app first."}
              </p>
            )}
            {!canConnect && (
              <p>Viewers cannot connect a mailbox. Ask an Admin for the Editor role.</p>
            )}
          </div>
        )}
      </div>

      {canManage && everyone !== null && (
        <div className="rounded-lg border bg-card shadow-sm">
          <div className="border-b p-4">
            <h2 className="text-lg font-semibold tracking-tight">All connections</h2>
            <p className="text-sm text-muted-foreground">
              You can see that a connection exists and revoke it. You cannot use or read it.
            </p>
          </div>
          <div className="overflow-x-auto">
            <table aria-label="All connections" className="w-full text-left text-sm">
              <thead>
                <tr className="border-b bg-muted/50 text-xs uppercase tracking-wide text-muted-foreground">
                  <th className="px-4 py-2.5 font-medium">Person</th>
                  <th className="px-4 py-2.5 font-medium">Account</th>
                  <th className="px-4 py-2.5 font-medium">Status</th>
                  <th className="px-4 py-2.5 font-medium">
                    <span className="sr-only">Actions</span>
                  </th>
                </tr>
              </thead>
              <tbody>
                {everyone.length === 0 && (
                  <tr>
                    <td colSpan={4} className="px-4 py-6 text-center text-muted-foreground">
                      No one has connected a mailbox yet.
                    </td>
                  </tr>
                )}
                {everyone.map((connection) => (
                  <tr key={connection.id} className="border-b last:border-0 hover:bg-accent/50">
                    <td className="px-4 py-3">{connection.owner_email ?? "You"}</td>
                    <td className="px-4 py-3">{connection.external_account_id}</td>
                    <td className="px-4 py-3">
                      <StatusBadge status={connection.status} />
                    </td>
                    <td className="px-4 py-3 text-right">
                      <Button
                        size="sm"
                        variant="outline"
                        aria-label={`Revoke ${connection.external_account_id} of ${
                          connection.owner_email ?? "you"
                        }`}
                        onClick={() => {
                          void disconnect(connection);
                        }}
                      >
                        Revoke
                      </Button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}
    </section>
  );
}

const BADGE_STYLES: Record<Connection["status"], string> = {
  active: "border-green-600/40 bg-green-600/10 text-green-800",
  expired: "border-amber-600/40 bg-amber-600/10 text-amber-800",
  revoked: "border-border bg-muted text-muted-foreground",
  error: "border-destructive/40 bg-destructive/10 text-destructive",
};

function StatusBadge({ status }: { status: Connection["status"] }) {
  return (
    <span
      className={`inline-flex items-center rounded-full border px-2.5 py-0.5 text-xs font-medium ${BADGE_STYLES[status]}`}
    >
      {STATUS_LABELS[status]}
    </span>
  );
}
