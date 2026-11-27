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

  return (
    <section className="space-y-6">
      <p className="text-sm text-muted-foreground">
        Connect your own Gmail so your workflows can read your mail. A connection is personal: only
        you can use it, and your workflows, schedules and webhooks use it as you. Nobody else, not
        even an Admin, can read your mailbox. Access is read-only: AgentFlow never sends mail.
      </p>

      {connected && (
        <p role="status" className="rounded-md border border-green-600/40 p-3 text-sm">
          Gmail connected.
        </p>
      )}
      {redirectError && (
        <p role="alert" className="text-sm text-destructive">
          {CONNECT_ERRORS[redirectError] ?? "The connection could not be completed. Try again."}
        </p>
      )}
      {loadError && (
        <p role="alert" className="text-sm text-destructive">
          {loadError}
        </p>
      )}
      {actionError && (
        <p role="alert" className="text-sm text-destructive">
          {actionError}
        </p>
      )}

      <div className="space-y-3">
        <h2 className="text-lg font-medium">My connections</h2>
        {mine !== null && (
          <ul aria-label="My connections" className="divide-y rounded-md border">
            {mine.length === 0 && (
              <li className="p-3 text-sm text-muted-foreground">
                You have not connected a mailbox yet.
              </li>
            )}
            {mine.map((connection) => (
              <li
                key={connection.id}
                aria-label={connection.external_account_id}
                className="space-y-2 p-3"
              >
                <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
                  <span className="font-medium">{connection.external_account_id}</span>
                  <span className="text-xs text-muted-foreground">
                    {STATUS_LABELS[connection.status]}
                  </span>
                  <span className="text-xs text-muted-foreground">
                    Connected {formatDate(connection.created_at)}
                  </span>
                </div>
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

        <Button
          disabled={connectDisabled}
          onClick={() => {
            void connect();
          }}
        >
          Connect Gmail
        </Button>
        {notConfigured && (
          <p role="note" className="text-sm text-muted-foreground">
            {canManage
              ? "Gmail cannot be connected until the Google app is configured. Set it up under Settings: Google app."
              : "Gmail cannot be connected yet: an Admin must configure the organization's Google app first."}
          </p>
        )}
        {!canConnect && (
          <p className="text-sm text-muted-foreground">
            Viewers cannot connect a mailbox. Ask an Admin for the Editor role.
          </p>
        )}
      </div>

      {canManage && everyone !== null && (
        <div className="space-y-3">
          <h2 className="text-lg font-medium">All connections</h2>
          <p className="text-sm text-muted-foreground">
            You can see that a connection exists and revoke it. You cannot use or read it.
          </p>
          <table aria-label="All connections" className="w-full text-left text-sm">
            <thead>
              <tr className="border-b text-xs uppercase text-muted-foreground">
                <th className="py-2 pr-3 font-medium">Person</th>
                <th className="py-2 pr-3 font-medium">Account</th>
                <th className="py-2 pr-3 font-medium">Status</th>
                <th className="py-2 font-medium">
                  <span className="sr-only">Actions</span>
                </th>
              </tr>
            </thead>
            <tbody>
              {everyone.length === 0 && (
                <tr>
                  <td colSpan={4} className="py-3 text-muted-foreground">
                    No one has connected a mailbox yet.
                  </td>
                </tr>
              )}
              {everyone.map((connection) => (
                <tr key={connection.id} className="border-b">
                  <td className="py-2 pr-3">{connection.owner_email ?? "You"}</td>
                  <td className="py-2 pr-3">{connection.external_account_id}</td>
                  <td className="py-2 pr-3">{STATUS_LABELS[connection.status]}</td>
                  <td className="py-2 text-right">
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
      )}
    </section>
  );
}
