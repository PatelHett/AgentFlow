"use client";

import { KeyRound, Plus, Sparkles } from "lucide-react";
import { useCallback, useEffect, useState, type SyntheticEvent } from "react";

import { Alert } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { EmptyState } from "@/components/ui/empty-state";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { SkeletonList } from "@/components/ui/skeleton";
import { cn } from "@/lib/utils";

import {
  ProviderApiError,
  providersApi,
  type LlmProvider,
  type ProviderChanges,
  type ProviderInput,
  type ProviderPreset,
  type ProvidersApi,
  type ProviderType,
  type TestResult,
} from "./api";

const TYPE_LABELS: Record<ProviderType, string> = {
  openai_compatible: "OpenAI-compatible (Groq, OpenRouter, ...)",
  openai: "OpenAI",
  ollama: "Ollama (local)",
  mock: "Mock (development only)",
};

interface Form {
  name: string;
  type: ProviderType;
  base_url: string;
  default_model: string;
  api_key: string; // write-only: never filled from the server
  enabled: boolean;
  is_default: boolean;
}

const EMPTY_FORM: Form = {
  name: "",
  type: "openai_compatible",
  base_url: "",
  default_model: "",
  api_key: "",
  enabled: true,
  is_default: false,
};

type Mode = { kind: "closed" } | { kind: "new" } | { kind: "edit"; provider: LlmProvider };

export interface LlmProvidersScreenProps {
  organizationId: string;
  role: string;
  api?: ProvidersApi;
}

function describe(error: unknown): string {
  return error instanceof ProviderApiError ? error.message : "Something went wrong. Try again.";
}

export function LlmProvidersScreen({
  organizationId,
  role,
  api = providersApi,
}: LlmProvidersScreenProps) {
  const canManage = role === "admin" || role === "owner";
  const [providers, setProviders] = useState<LlmProvider[] | null>(null);
  const [presets, setPresets] = useState<ProviderPreset[]>([]);
  const [loadError, setLoadError] = useState("");
  const [mode, setMode] = useState<Mode>({ kind: "closed" });
  const [form, setForm] = useState<Form>(EMPTY_FORM);
  const [formError, setFormError] = useState("");
  const [saving, setSaving] = useState(false);
  const [confirmingDelete, setConfirmingDelete] = useState<string | null>(null);
  const [results, setResults] = useState<Record<string, TestResult | "testing">>({});
  const [rowError, setRowError] = useState("");

  const refresh = useCallback(async () => {
    try {
      setProviders(await api.list(organizationId));
      setPresets(await api.presets(organizationId));
    } catch (error) {
      setLoadError(describe(error));
    }
  }, [api, organizationId]);

  useEffect(() => {
    void refresh();
  }, [refresh]);

  const setField = <K extends keyof Form>(key: K, value: Form[K]) => {
    setForm((current) => ({ ...current, [key]: value }));
  };

  const openNew = () => {
    setForm(EMPTY_FORM);
    setFormError("");
    setMode({ kind: "new" });
  };

  const openEdit = (provider: LlmProvider) => {
    setForm({
      name: provider.name,
      type: provider.type,
      base_url: provider.base_url ?? "",
      default_model: provider.default_model ?? "",
      api_key: "",
      enabled: provider.enabled,
      is_default: provider.is_default,
    });
    setFormError("");
    setMode({ kind: "edit", provider });
  };

  const closeForm = () => {
    setForm(EMPTY_FORM); // the typed key never outlives the form
    setMode({ kind: "closed" });
  };

  const applyPreset = (presetId: string) => {
    const preset = presets.find((p) => p.id === presetId);
    if (!preset) return;
    setForm((current) => ({
      ...current,
      name: preset.label,
      type: preset.type,
      base_url: preset.base_url ?? "",
      default_model: preset.default_model ?? "",
    }));
  };

  const save = async (event: SyntheticEvent) => {
    event.preventDefault();
    setSaving(true);
    setFormError("");
    const common = {
      name: form.name.trim(),
      base_url: form.base_url.trim() || null,
      default_model: form.default_model.trim() || null,
      enabled: form.enabled,
      is_default: form.is_default,
    };
    try {
      if (mode.kind === "edit") {
        const changes: ProviderChanges = { ...common };
        if (form.api_key) changes.api_key = form.api_key;
        await api.update(organizationId, mode.provider.id, changes);
      } else {
        const input: ProviderInput = { ...common, type: form.type };
        if (form.api_key) input.api_key = form.api_key;
        await api.create(organizationId, input);
      }
      closeForm();
      await refresh();
    } catch (error) {
      setFormError(describe(error));
    } finally {
      setSaving(false);
    }
  };

  const setDefault = async (provider: LlmProvider) => {
    setRowError("");
    try {
      await api.update(organizationId, provider.id, { is_default: true });
      await refresh();
    } catch (error) {
      setRowError(describe(error));
    }
  };

  const remove = async (provider: LlmProvider) => {
    setRowError("");
    try {
      await api.remove(organizationId, provider.id);
      setConfirmingDelete(null);
      setProviders((current) => current?.filter((p) => p.id !== provider.id) ?? null);
    } catch (error) {
      setRowError(describe(error));
    }
  };

  const testConnection = async (provider: LlmProvider) => {
    setResults((current) => ({ ...current, [provider.id]: "testing" }));
    try {
      const result = await api.test(organizationId, provider.id);
      setResults((current) => ({ ...current, [provider.id]: result }));
    } catch (error) {
      setResults((current) => ({
        ...current,
        [provider.id]: { ok: false, model: null, latency_ms: null, error: describe(error) },
      }));
    }
  };

  const editing = mode.kind === "edit" ? mode.provider : null;

  return (
    <section className="space-y-4">
      {!canManage && (
        <Alert role="note">
          Only Admins and Owners can change LLM providers. You can see which ones are configured.
        </Alert>
      )}
      {loadError && (
        <Alert
          tone="danger"
          title="Providers could not be loaded"
          action={
            <Button
              size="sm"
              variant="outline"
              onClick={() => {
                setLoadError("");
                void refresh();
              }}
            >
              Try again
            </Button>
          }
        >
          {loadError}
        </Alert>
      )}
      {rowError && <Alert tone="danger">{rowError}</Alert>}
      {providers === null && !loadError && <SkeletonList rows={2} label="Loading LLM providers" />}
      {providers !== null && (
        <div className="space-y-2">
          <div className="flex flex-wrap items-end justify-between gap-3">
            <p className="text-sm text-muted-foreground">
              Agents and the workflow generator use the default provider unless an Agent names its
              own.
            </p>
            {canManage && mode.kind === "closed" && (
              <Button onClick={openNew}>
                <Plus aria-hidden="true" />
                Add provider
              </Button>
            )}
          </div>
          <ul
            aria-label="LLM providers"
            className="divide-y overflow-hidden rounded-xl border bg-card shadow-sm"
          >
            {providers.length === 0 && (
              <li>
                <EmptyState
                  className="rounded-none border-0"
                  icon={Sparkles}
                  title="No providers yet"
                  description="The environment default is used. Add a provider to choose the model and key your organization uses."
                />
              </li>
            )}
            {providers.map((provider) => {
              const result = results[provider.id];
              return (
                <li key={provider.id} aria-label={provider.name} className="flex gap-3 p-4">
                  <span
                    aria-hidden="true"
                    className="flex size-9 shrink-0 items-center justify-center rounded-lg bg-indigo-500/10 text-indigo-600 dark:text-indigo-400"
                  >
                    <Sparkles className="size-4" />
                  </span>
                  <div className="min-w-0 flex-1 space-y-2">
                    <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
                      <span className="font-medium">{provider.name}</span>
                      {provider.is_default && <Badge tone="primary">Default</Badge>}
                      {!provider.enabled && <Badge>Disabled</Badge>}
                      <span className="text-xs text-muted-foreground">
                        {TYPE_LABELS[provider.type]}
                      </span>
                    </div>
                    <div className="flex flex-wrap gap-x-4 gap-y-1 text-sm text-muted-foreground">
                      {provider.base_url && <span className="break-all">{provider.base_url}</span>}
                      {provider.default_model && (
                        <span className="font-mono text-xs leading-5">
                          {provider.default_model}
                        </span>
                      )}
                      <span className="inline-flex items-center gap-1">
                        <KeyRound aria-hidden="true" className="size-3.5" />
                        {provider.has_key ? "key saved" : "no key"}
                      </span>
                    </div>
                    {canManage && (
                      <div className="flex flex-wrap gap-2">
                        <Button
                          size="sm"
                          variant="outline"
                          onClick={() => {
                            void testConnection(provider);
                          }}
                        >
                          Test connection
                        </Button>
                        <Button
                          size="sm"
                          variant="outline"
                          onClick={() => {
                            openEdit(provider);
                          }}
                        >
                          Edit
                        </Button>
                        {!provider.is_default && provider.enabled && (
                          <Button
                            size="sm"
                            variant="outline"
                            onClick={() => {
                              void setDefault(provider);
                            }}
                          >
                            Set default
                          </Button>
                        )}
                        {confirmingDelete === provider.id ? (
                          <>
                            <Button
                              size="sm"
                              variant="destructive"
                              onClick={() => {
                                void remove(provider);
                              }}
                            >
                              Confirm delete
                            </Button>
                            <Button
                              size="sm"
                              variant="ghost"
                              onClick={() => {
                                setConfirmingDelete(null);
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
                              setConfirmingDelete(provider.id);
                            }}
                          >
                            Delete
                          </Button>
                        )}
                      </div>
                    )}
                    {result !== undefined && (
                      <p
                        role="status"
                        className={cn(
                          "text-sm",
                          result !== "testing" &&
                            (result.ok
                              ? "text-emerald-700 dark:text-emerald-400"
                              : "text-red-700 dark:text-red-400"),
                        )}
                      >
                        {result === "testing"
                          ? "Testing…"
                          : result.ok
                            ? `Connection OK${result.model ? ` (${result.model}` : ""}${
                                result.latency_ms !== null
                                  ? `, ${String(result.latency_ms)} ms`
                                  : ""
                              }${result.model ? ")" : ""}`
                            : `Connection failed: ${result.error ?? "unknown error"}`}
                      </p>
                    )}
                  </div>
                </li>
              );
            })}
          </ul>
        </div>
      )}

      {canManage && mode.kind !== "closed" && (
        <form
          aria-label={editing ? `Edit ${editing.name}` : "Add provider"}
          onSubmit={(event) => {
            void save(event);
          }}
          className="space-y-4 rounded-xl border bg-card p-5 shadow-sm"
        >
          <h2 className="text-base font-semibold tracking-tight">
            {editing ? `Edit ${editing.name}` : "Add a provider"}
          </h2>
          {mode.kind === "new" && (
            <div className="space-y-1.5">
              <Label htmlFor="llm-preset">Preset</Label>
              <select
                id="llm-preset"
                className="select-field w-full"
                defaultValue=""
                onChange={(event) => {
                  applyPreset(event.target.value);
                }}
              >
                <option value="">Custom</option>
                {presets.map((preset) => (
                  <option key={preset.id} value={preset.id}>
                    {preset.label}
                  </option>
                ))}
              </select>
            </div>
          )}
          <div className="space-y-1.5">
            <Label htmlFor="llm-name">Name</Label>
            <Input
              id="llm-name"
              required
              maxLength={100}
              value={form.name}
              onChange={(event) => {
                setField("name", event.target.value);
              }}
            />
          </div>
          {mode.kind === "new" && (
            <div className="space-y-1.5">
              <Label htmlFor="llm-type">Type</Label>
              <select
                id="llm-type"
                className="select-field w-full"
                value={form.type}
                onChange={(event) => {
                  setField("type", event.target.value as ProviderType);
                }}
              >
                {(Object.keys(TYPE_LABELS) as ProviderType[]).map((type) => (
                  <option key={type} value={type}>
                    {TYPE_LABELS[type]}
                  </option>
                ))}
              </select>
            </div>
          )}
          <div className="space-y-1.5">
            <Label htmlFor="llm-base-url">Base URL</Label>
            <Input
              id="llm-base-url"
              type="url"
              value={form.base_url}
              onChange={(event) => {
                setField("base_url", event.target.value);
              }}
            />
          </div>
          <div className="space-y-1.5">
            <Label htmlFor="llm-model">Model</Label>
            <Input
              id="llm-model"
              value={form.default_model}
              onChange={(event) => {
                setField("default_model", event.target.value);
              }}
            />
          </div>
          {(form.type === "openai_compatible" || form.type === "openai") && (
            <div className="space-y-1.5">
              <Label htmlFor="llm-api-key">API key</Label>
              <Input
                id="llm-api-key"
                type="password"
                autoComplete="off"
                spellCheck={false}
                value={form.api_key}
                placeholder={
                  editing?.has_key
                    ? "Key saved. Type a new key to replace it."
                    : "Paste the key here"
                }
                onChange={(event) => {
                  setField("api_key", event.target.value);
                }}
              />
              <p className="text-xs text-muted-foreground">
                {editing?.has_key
                  ? "A key is saved. It is never shown; leave this empty to keep it."
                  : "Write-only: stored encrypted and never shown again."}
              </p>
            </div>
          )}
          <div className="flex gap-6 text-sm">
            <label className="flex items-center gap-2">
              <input
                type="checkbox"
                checked={form.enabled}
                onChange={(event) => {
                  setField("enabled", event.target.checked);
                }}
              />
              Enabled
            </label>
            <label className="flex items-center gap-2">
              <input
                type="checkbox"
                checked={form.is_default}
                onChange={(event) => {
                  setField("is_default", event.target.checked);
                }}
              />
              Use as the organization default
            </label>
          </div>
          {formError && <Alert tone="danger">{formError}</Alert>}
          <div className="flex gap-2">
            <Button type="submit" disabled={saving}>
              Save
            </Button>
            <Button type="button" variant="ghost" onClick={closeForm}>
              Cancel
            </Button>
          </div>
        </form>
      )}
    </section>
  );
}
