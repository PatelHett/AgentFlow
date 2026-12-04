"use client";

import { CheckCircle2 } from "lucide-react";
import { useEffect, useState, type SyntheticEvent } from "react";

import { Alert } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Skeleton } from "@/components/ui/skeleton";

import {
  ConnectionsApiError,
  connectionsApi,
  type ConnectionsApi,
  type GoogleAppStatus,
} from "./api";

const CALLBACK_PATH = "/api/integrations/gmail/callback";

export interface GoogleAppScreenProps {
  organizationId: string;
  role: string;
  api?: ConnectionsApi;
  /** The origin this page is served from, offered as the public base URL when none is saved. */
  defaultOrigin?: string;
}

function describe(error: unknown): string {
  return error instanceof ConnectionsApiError ? error.message : "Something went wrong. Try again.";
}

/** The redirect URI the server will send, shown before saving so it can be pasted into Google. */
export function previewRedirectUri(raw: string): string | null {
  try {
    const url = new URL(raw.trim());
    if (url.protocol !== "https:" && url.protocol !== "http:") return null;
    return `${url.origin}${CALLBACK_PATH}`;
  } catch {
    return null;
  }
}

const SETUP_STEPS = [
  "In Google Cloud Console, open (or create) a project owned by your Workspace organization and enable the Gmail API.",
  "Under Google Auth platform, Branding and Audience: set the user type to Internal. Internal apps need no Google verification and only your Workspace users can sign in.",
  "Under Data access, add the single scope https://www.googleapis.com/auth/gmail.readonly. Nothing else is needed: AgentFlow never sends mail.",
  "Under Clients, create an OAuth client of type Web application and paste the redirect URI shown above into Authorized redirect URIs, exactly as shown.",
  "Copy the client ID and client secret into this form and save. The secret is stored encrypted and never shown again.",
];

export function GoogleAppScreen({
  organizationId,
  role,
  api = connectionsApi,
  defaultOrigin = "",
}: GoogleAppScreenProps) {
  const canManage = role === "admin" || role === "owner";
  const [status, setStatus] = useState<GoogleAppStatus | null>(null);
  const [clientId, setClientId] = useState("");
  const [secret, setSecret] = useState(""); // write-only: never filled from the server
  const [baseUrl, setBaseUrl] = useState("");
  const [error, setError] = useState("");
  const [saved, setSaved] = useState(false);
  const [saving, setSaving] = useState(false);
  const [copied, setCopied] = useState(false);
  const [confirmingRemove, setConfirmingRemove] = useState(false);

  const [reloads, setReloads] = useState(0);

  useEffect(() => {
    const guard = { cancelled: false };
    void (async () => {
      try {
        const current = await api.googleApp(organizationId);
        if (guard.cancelled) return;
        setStatus(current);
        setClientId(current.client_id ?? "");
        setBaseUrl(current.public_base_url ?? defaultOrigin);
      } catch (caught) {
        if (!guard.cancelled) setError(describe(caught));
      }
    })();
    return () => {
      guard.cancelled = true;
    };
  }, [api, organizationId, defaultOrigin, reloads]);

  const redirectUri = previewRedirectUri(baseUrl);

  const save = async (event: SyntheticEvent) => {
    event.preventDefault();
    setSaving(true);
    setError("");
    setSaved(false);
    try {
      const input = {
        client_id: clientId.trim(),
        public_base_url: baseUrl.trim(),
        ...(secret ? { client_secret: secret } : {}),
      };
      setStatus(await api.saveGoogleApp(organizationId, input));
      setSecret(""); // the typed secret never outlives the request
      setSaved(true);
    } catch (caught) {
      setError(describe(caught));
    } finally {
      setSaving(false);
    }
  };

  const remove = async () => {
    setError("");
    try {
      await api.removeGoogleApp(organizationId);
      setConfirmingRemove(false);
      setSecret("");
      setReloads((n) => n + 1);
    } catch (caught) {
      setError(describe(caught));
    }
  };

  const copy = async () => {
    if (!redirectUri) return;
    try {
      await navigator.clipboard.writeText(redirectUri);
      setCopied(true);
    } catch {
      setCopied(false); // the URI is on screen and selectable
    }
  };

  return (
    <section className="space-y-6">
      {status === null && !error && (
        <div aria-busy="true" className="space-y-3 rounded-xl border bg-card p-5 shadow-sm">
          <span className="sr-only">Loading the Google app</span>
          <Skeleton className="h-4 w-1/2" />
          <Skeleton className="h-9 w-full" />
          <Skeleton className="h-9 w-full" />
        </div>
      )}
      {status !== null && (
        <Alert role="status" tone={status.configured ? "success" : "warning"}>
          {status.configured
            ? status.source === "environment"
              ? "Configured through the server's environment variables. Saving here replaces them for this organization."
              : "Configured. Members can connect their Gmail."
            : "Not configured. Members cannot connect Gmail until you save the Google app below."}
        </Alert>
      )}
      {!canManage && status !== null && (
        <Alert role="note">
          Only Admins and Owners can change the Google app. You can see whether it is configured.
        </Alert>
      )}
      {error && <Alert tone="danger">{error}</Alert>}

      {canManage && (
        <form
          aria-label="Google app"
          onSubmit={(event) => {
            void save(event);
          }}
          className="space-y-4 rounded-xl border bg-card p-5 shadow-sm"
        >
          <div className="space-y-1.5">
            <Label htmlFor="google-base-url">Public base URL</Label>
            <Input
              id="google-base-url"
              type="url"
              required
              placeholder="https://agentflow.example.com"
              value={baseUrl}
              onChange={(event) => {
                setBaseUrl(event.target.value);
              }}
            />
            <p className="text-xs text-muted-foreground">
              The address people open AgentFlow at. Use https (http is allowed for localhost only).
            </p>
          </div>

          <div className="space-y-1.5">
            <Label htmlFor="google-redirect-uri">Redirect URI to paste into Google Console</Label>
            <div className="flex gap-2">
              <Input
                id="google-redirect-uri"
                readOnly
                value={redirectUri ?? "Enter a valid public base URL"}
                onFocus={(event) => {
                  event.currentTarget.select();
                }}
              />
              <Button
                type="button"
                variant="outline"
                disabled={!redirectUri}
                onClick={() => {
                  void copy();
                }}
              >
                {copied ? "Copied" : "Copy"}
              </Button>
            </div>
          </div>

          <div className="space-y-1.5">
            <Label htmlFor="google-client-id">Client ID</Label>
            <Input
              id="google-client-id"
              required
              autoComplete="off"
              spellCheck={false}
              placeholder="1234567890-abc.apps.googleusercontent.com"
              value={clientId}
              onChange={(event) => {
                setClientId(event.target.value);
              }}
            />
          </div>

          <div className="space-y-1.5">
            <Label htmlFor="google-client-secret">Client secret</Label>
            <Input
              id="google-client-secret"
              type="password"
              autoComplete="off"
              spellCheck={false}
              required={!status?.has_secret}
              value={secret}
              placeholder={
                status?.has_secret
                  ? "Secret saved. Type a new secret to replace it."
                  : "Paste the secret here"
              }
              onChange={(event) => {
                setSecret(event.target.value);
              }}
            />
            <p className="text-xs text-muted-foreground">
              {status?.has_secret
                ? "A secret is saved. It is never shown; leave this empty to keep it."
                : "Write-only: stored encrypted and never shown again."}
            </p>
          </div>

          <p className="text-xs text-muted-foreground">
            Changing the client ID or secret invalidates connections made with the old app: people
            reconnect once.
          </p>
          {saved && (
            <p
              role="status"
              className="flex items-center gap-1.5 text-sm text-emerald-700 dark:text-emerald-400"
            >
              <CheckCircle2 aria-hidden="true" className="size-4" />
              Saved.
            </p>
          )}
          <div className="flex flex-wrap gap-2">
            <Button type="submit" disabled={saving}>
              Save
            </Button>
            {status?.has_secret &&
              (confirmingRemove ? (
                <>
                  <Button
                    type="button"
                    variant="destructive"
                    onClick={() => {
                      void remove();
                    }}
                  >
                    Confirm remove
                  </Button>
                  <Button
                    type="button"
                    variant="ghost"
                    onClick={() => {
                      setConfirmingRemove(false);
                    }}
                  >
                    Cancel
                  </Button>
                </>
              ) : (
                <Button
                  type="button"
                  variant="ghost"
                  onClick={() => {
                    setConfirmingRemove(true);
                  }}
                >
                  Remove Google app
                </Button>
              ))}
          </div>
        </form>
      )}

      <div className="space-y-3 rounded-xl border bg-card p-5 shadow-sm">
        <h2 className="text-base font-semibold tracking-tight">
          How to set it up in Google Console
        </h2>
        <ol aria-label="Google Console setup" className="space-y-3 text-sm">
          {SETUP_STEPS.map((step, index) => (
            <li key={step} className="flex gap-3">
              <span
                aria-hidden="true"
                className="flex size-6 shrink-0 items-center justify-center rounded-full bg-muted text-xs font-semibold text-muted-foreground"
              >
                {index + 1}
              </span>
              <span className="pt-0.5">{step}</span>
            </li>
          ))}
        </ol>
      </div>
    </section>
  );
}
