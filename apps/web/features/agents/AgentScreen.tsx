"use client";

import Link from "next/link";
import { useCallback, useEffect, useMemo, useState } from "react";

import { Alert } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Page } from "@/components/ui/page";
import { PageHeader } from "@/components/ui/page-header";
import { Skeleton } from "@/components/ui/skeleton";
import { Textarea } from "@/components/ui/textarea";
import { getMe } from "@/lib/apiClient";

import {
  AgentApiError,
  archiveAgent,
  getAgent,
  listDelegateOptions,
  listTools,
  listVersions,
  publishAgent,
  restoreVersion,
  runPlayground,
  saveDraft,
  type AgentDto,
  type AgentLimits,
  type AgentSettings,
  type AgentVersionDto,
  type ExecutionMode,
  type ToolDto,
} from "./agentApi";
import { DelegatePicker, type DelegateOption } from "./components/DelegatePicker";
import { Playground } from "./components/Playground";
import { ToolPermissions } from "./components/ToolPermissions";
import { VersionHistory } from "./components/VersionHistory";
import {
  LIMIT_MAXIMA,
  MAX_STEP_TOKENS,
  draftProblems,
  looksLikeSecret,
  publishMessage,
  sameSettings,
  sensitiveSelected,
} from "./model";

const WRITE_ROLES = new Set(["owner", "admin", "editor"]);

const LIMIT_LABELS: Record<Exclude<keyof AgentLimits, "max_tokens">, string> = {
  max_tool_calls: "Max tool calls",
  max_retries: "Max retries",
  timeout_seconds: "Timeout (seconds)",
  delegation_depth: "Delegation depth",
  token_budget: "Token budget (shared with delegates)",
};

export interface AgentScreenProps {
  organizationId: string;
  agentId: string;
}

export function AgentScreen({ organizationId, agentId }: AgentScreenProps) {
  const [agent, setAgent] = useState<AgentDto | null>(null);
  const [draft, setDraft] = useState<AgentSettings | null>(null);
  const [versions, setVersions] = useState<AgentVersionDto[]>([]);
  const [tools, setTools] = useState<ToolDto[]>([]);
  const [delegateOptions, setDelegateOptions] = useState<DelegateOption[]>([]);
  const [role, setRole] = useState("viewer");
  const [changeNote, setChangeNote] = useState("");
  const [promptReviewed, setPromptReviewed] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [conflict, setConflict] = useState(false);
  const [notice, setNotice] = useState("");

  const fetchAll = useCallback(
    async () =>
      Promise.all([
        getAgent(organizationId, agentId),
        listVersions(organizationId, agentId),
        listTools(organizationId),
        getMe(),
        listDelegateOptions(organizationId, agentId),
      ]),
    [organizationId, agentId],
  );

  const apply = useCallback(
    ([loaded, history, catalogue, me, delegates]: Awaited<ReturnType<typeof fetchAll>>) => {
      setAgent(loaded);
      setDraft(loaded.draft);
      setVersions(history);
      setTools(catalogue);
      setDelegateOptions(delegates);
      setRole(me.memberships.find((m) => m.organization_id === organizationId)?.role ?? "viewer");
      setConflict(false);
    },
    [organizationId],
  );

  useEffect(() => {
    void (async () => {
      try {
        apply(await fetchAll());
      } catch {
        setError("The Agent could not be loaded.");
      }
    })();
  }, [fetchAll, apply]);

  const dirty = useMemo(
    () => agent !== null && draft !== null && !sameSettings(agent.draft, draft),
    [agent, draft],
  );
  const problems = useMemo(() => (draft ? draftProblems(draft) : []), [draft]);

  if (error && agent === null)
    return (
      <Page width="narrow">
        <PageHeader title="Agent" back={{ href: "/agents", label: "All Agents" }} />
        <Alert
          tone="danger"
          title="This Agent could not be opened"
          action={
            <Button asChild size="sm" variant="outline">
              <Link href="/agents">Back to all Agents</Link>
            </Button>
          }
        >
          {error}
        </Alert>
      </Page>
    );
  if (agent === null || draft === null)
    return (
      <Page width="narrow">
        <div aria-busy="true" className="space-y-6">
          <span className="sr-only">Loading the Agent</span>
          <div className="space-y-2">
            <Skeleton className="h-4 w-24" />
            <Skeleton className="h-8 w-64" />
            <Skeleton className="h-4 w-48" />
          </div>
          {[0, 1, 2].map((n) => (
            <div key={n} className="space-y-3 rounded-xl border bg-card p-5 shadow-sm">
              <Skeleton className="h-4 w-32" />
              <Skeleton className="h-9 w-full" />
              <Skeleton className="h-9 w-2/3" />
            </div>
          ))}
        </div>
      </Page>
    );

  const canWrite = WRITE_ROLES.has(role);
  const archived = agent.status === "archived";
  const readOnly = !canWrite;
  const sensitive = sensitiveSelected(draft, tools);
  const autonomousConflict = draft.execution_mode === "autonomous" && sensitive.length > 0;
  const edit = (changes: Partial<AgentSettings>) => {
    setDraft({ ...draft, ...changes });
    setNotice("");
  };
  const setLimit = (key: keyof typeof LIMIT_LABELS, raw: string) => {
    edit({ limits: { ...draft.limits, [key]: raw === "" ? 0 : Number(raw) } });
  };
  const setTokenBudget = (raw: string) => {
    const limits = { ...draft.limits };
    if (raw === "") delete limits.max_tokens;
    else limits.max_tokens = Number(raw);
    edit({ limits });
  };

  /** Run a server action: one request in flight, errors shown in plain language. */
  const act = async (action: () => Promise<void>) => {
    setBusy(true);
    setError("");
    try {
      await action();
    } catch (caught) {
      if (caught instanceof AgentApiError && caught.code === "draft_conflict") {
        setConflict(true);
      } else if (caught instanceof AgentApiError) {
        setError(publishMessage(caught.code, caught.tools, caught.message));
      } else {
        setError("The request failed.");
      }
    } finally {
      setBusy(false);
    }
  };

  const save = async (): Promise<AgentDto> => {
    const saved = await saveDraft(organizationId, agent.id, draft, agent.revision);
    setAgent(saved);
    setDraft(saved.draft);
    return saved;
  };

  const onSave = () =>
    act(async () => {
      await save();
      setNotice("Draft saved. Nothing that runs has changed until you publish.");
    });

  const onPublish = () =>
    act(async () => {
      if (dirty) await save();
      const note = changeNote.trim() || null;
      const version =
        agent.imported_unreviewed === true
          ? await publishAgent(organizationId, agent.id, note, promptReviewed)
          : await publishAgent(organizationId, agent.id, note);
      setChangeNote("");
      setPromptReviewed(false);
      setVersions(await listVersions(organizationId, agent.id));
      setAgent(await getAgent(organizationId, agent.id));
      setNotice(`Published version ${String(version.version)}.`);
    });

  const onRestore = (version: number) =>
    act(async () => {
      const restored = await restoreVersion(organizationId, agent.id, version);
      setAgent(restored);
      setDraft(restored.draft);
      setNotice(
        `Version ${String(version)} was copied into the Draft. Publish to make it current.`,
      );
    });

  const onArchive = () =>
    act(async () => {
      const archivedAgent = await archiveAgent(organizationId, agent.id);
      setAgent(archivedAgent);
      setNotice("Agent archived: it cannot be newly referenced or published; versions still run.");
    });

  return (
    <Page width="narrow">
      <PageHeader title={agent.name} back={{ href: "/agents", label: "All Agents" }}>
        <p
          role="status"
          className="flex flex-wrap items-center gap-2 text-sm text-muted-foreground"
        >
          <span className={dirty ? "text-amber-700 dark:text-amber-400" : undefined}>
            {agent.latest_version === null
              ? "Draft (never published)"
              : `Latest published: version ${String(agent.latest_version)}`}
            {" · "}
            {dirty ? "Unsaved changes" : "All changes saved"}
            {archived ? " · Archived" : ""}
          </span>
        </p>
      </PageHeader>

      {readOnly && (
        <Alert role="note">
          You have read-only access. Editors and above can change this Agent.
        </Alert>
      )}
      {conflict && (
        <Alert
          tone="danger"
          title="Someone else changed this Agent; reload."
          action={
            <Button
              type="button"
              size="sm"
              variant="outline"
              onClick={() => {
                void (async () => {
                  try {
                    apply(await fetchAll());
                  } catch {
                    setError("The Agent could not be reloaded.");
                  }
                })();
              }}
            >
              Reload
            </Button>
          }
        >
          Reloading shows their version. Copy anything you want to keep first.
        </Alert>
      )}
      {error && <Alert tone="danger">{error}</Alert>}
      {notice && (
        <Alert tone="success" role="note">
          {notice}
        </Alert>
      )}

      <section
        aria-labelledby="basic-heading"
        className="space-y-3 rounded-xl border bg-card p-5 shadow-sm"
      >
        <h2 id="basic-heading" className="text-base font-semibold tracking-tight">
          Basic info
        </h2>
        <div className="space-y-1.5">
          <Label htmlFor="agent-name">Name</Label>
          <Input
            id="agent-name"
            value={draft.name}
            disabled={readOnly}
            onChange={(event) => {
              edit({ name: event.target.value });
            }}
          />
        </div>
        <div className="space-y-1.5">
          <Label htmlFor="agent-description">Description</Label>
          <Textarea
            id="agent-description"
            value={draft.description}
            disabled={readOnly}
            onChange={(event) => {
              edit({ description: event.target.value });
            }}
          />
        </div>
      </section>

      <section
        aria-labelledby="prompt-heading"
        className="space-y-3 rounded-xl border bg-card p-5 shadow-sm"
      >
        <h2 id="prompt-heading" className="text-base font-semibold tracking-tight">
          System prompt
        </h2>
        <Textarea
          aria-label="System prompt"
          className="min-h-40 font-mono"
          value={draft.system_prompt}
          disabled={readOnly}
          onChange={(event) => {
            edit({ system_prompt: event.target.value });
          }}
        />
        <p className="text-xs text-muted-foreground">
          Stored and shown as plain text. A prompt cannot grant permissions: Tool access comes only
          from the Tool permissions below.
        </p>
        {looksLikeSecret(draft.system_prompt) && (
          <p role="alert" className="text-sm text-amber-800 dark:text-amber-300">
            This prompt looks like it contains a secret (a key, token or password). Prompts must
            contain no secrets: remove it.
          </p>
        )}
        <h3 className="text-sm font-medium">Version history</h3>
        <VersionHistory
          versions={versions}
          canWrite={canWrite}
          busy={busy}
          onRestore={(version) => {
            void onRestore(version);
          }}
        />
      </section>

      <section
        aria-labelledby="model-heading"
        className="space-y-3 rounded-xl border bg-card p-5 shadow-sm"
      >
        <h2 id="model-heading" className="text-base font-semibold tracking-tight">
          Model
        </h2>
        <div className="grid grid-cols-3 gap-3">
          <div className="space-y-1.5">
            <Label htmlFor="agent-provider">Provider</Label>
            <Input
              id="agent-provider"
              value={draft.provider}
              disabled={readOnly}
              onChange={(event) => {
                edit({ provider: event.target.value });
              }}
            />
          </div>
          <div className="space-y-1.5">
            <Label htmlFor="agent-model">Model</Label>
            <Input
              id="agent-model"
              value={draft.model}
              disabled={readOnly}
              onChange={(event) => {
                edit({ model: event.target.value });
              }}
            />
          </div>
          <div className="space-y-1.5">
            <Label htmlFor="agent-temperature">Temperature</Label>
            <Input
              id="agent-temperature"
              type="number"
              step="0.1"
              min={0}
              max={2}
              value={draft.temperature}
              disabled={readOnly}
              onChange={(event) => {
                edit({ temperature: Number(event.target.value) });
              }}
            />
          </div>
        </div>
        <p className="text-xs text-muted-foreground">
          Capability flags (tool calling, structured output) are checked when you publish.
        </p>
      </section>

      <section
        aria-labelledby="tools-heading"
        className="space-y-3 rounded-xl border bg-card p-5 shadow-sm"
      >
        <h2 id="tools-heading" className="sr-only">
          Tools
        </h2>
        <ToolPermissions
          catalogue={tools}
          selected={draft.allowed_tools}
          mode={draft.execution_mode}
          readOnly={readOnly}
          onToggle={(tool) => {
            edit({
              allowed_tools: draft.allowed_tools.includes(tool)
                ? draft.allowed_tools.filter((t) => t !== tool)
                : [...draft.allowed_tools, tool],
            });
          }}
        />
      </section>

      <section
        aria-labelledby="limits-heading"
        className="space-y-3 rounded-xl border bg-card p-5 shadow-sm"
      >
        <h2 id="limits-heading" className="text-base font-semibold tracking-tight">
          Execution limits
        </h2>
        <div className="grid grid-cols-2 gap-3">
          {(Object.keys(LIMIT_LABELS) as (keyof typeof LIMIT_LABELS)[]).map((key) => (
            <div key={key} className="space-y-1.5">
              <Label htmlFor={`limit-${key}`}>{LIMIT_LABELS[key]}</Label>
              <Input
                id={`limit-${key}`}
                type="number"
                min={0}
                max={LIMIT_MAXIMA[key]}
                value={draft.limits[key]}
                disabled={readOnly}
                onChange={(event) => {
                  setLimit(key, event.target.value);
                }}
              />
              <p className="text-xs text-muted-foreground">Maximum {LIMIT_MAXIMA[key]}</p>
            </div>
          ))}
          <div className="space-y-1.5">
            <Label htmlFor="limit-max_tokens">Step token budget (optional)</Label>
            <Input
              id="limit-max_tokens"
              type="number"
              min={1}
              max={MAX_STEP_TOKENS}
              value={draft.limits.max_tokens ?? ""}
              disabled={readOnly}
              onChange={(event) => {
                setTokenBudget(event.target.value);
              }}
            />
            <p className="text-xs text-muted-foreground">
              Shared by every attempt and every Evaluator call of one Step.
            </p>
          </div>
        </div>
        <p className="text-xs text-muted-foreground">
          To use this Agent as an Evaluator (set on a Node, never here): publish it with delegation
          depth 0 and without a Sensitive Tool, on a model with structured output.
        </p>
      </section>

      <DelegatePicker
        options={delegateOptions}
        selected={draft.delegates}
        depth={draft.limits.delegation_depth}
        readOnly={readOnly}
        onToggle={(versionId) => {
          edit({
            delegates: draft.delegates.includes(versionId)
              ? draft.delegates.filter((id) => id !== versionId)
              : [...draft.delegates, versionId],
          });
        }}
      />

      <fieldset className="space-y-2 rounded-xl border bg-card p-5 shadow-sm" disabled={readOnly}>
        <legend className="text-base font-semibold tracking-tight">Execution mode</legend>
        {(
          [
            ["approval", "Approval (default)", "Sensitive Tools pause for a person's approval."],
            ["autonomous", "Autonomous", "Non-sensitive Tools only. Sensitive Tools are rejected."],
          ] as [ExecutionMode, string, string][]
        ).map(([value, label, help]) => (
          <label key={value} className="flex items-start gap-2 text-sm">
            <input
              type="radio"
              name="execution-mode"
              checked={draft.execution_mode === value}
              onChange={() => {
                edit({ execution_mode: value });
              }}
            />
            <span>
              {label}
              <span className="block text-xs text-muted-foreground">{help}</span>
            </span>
          </label>
        ))}
      </fieldset>

      <Playground
        dirty={dirty}
        disabled={readOnly || problems.length > 0}
        onRun={(input) => runPlayground(organizationId, agent.id, input)}
      />

      {problems.length > 0 && (
        <ul aria-label="Problems" className="list-disc pl-5 text-sm text-destructive">
          {problems.map((problem) => (
            <li key={problem}>{problem}</li>
          ))}
        </ul>
      )}

      {canWrite && (
        <section aria-label="Actions" className="space-y-3 rounded-xl border bg-card p-5 shadow-sm">
          {agent.imported_unreviewed === true && (
            <div role="alert" className="space-y-2 rounded-md border border-amber-500 p-3 text-sm">
              <p className="font-medium">Imported, review before running</p>
              <p>
                This Agent came from an imported file. Its prompt was written by someone else and is
                only data until you have read it. It cannot run until you publish it.
              </p>
              <label className="flex items-center gap-2">
                <input
                  type="checkbox"
                  checked={promptReviewed}
                  onChange={(event) => {
                    setPromptReviewed(event.target.checked);
                  }}
                />
                I have read this system prompt
              </label>
            </div>
          )}
          <div className="space-y-1.5">
            <Label htmlFor="change-note">Change note (optional)</Label>
            <Input
              id="change-note"
              value={changeNote}
              maxLength={500}
              onChange={(event) => {
                setChangeNote(event.target.value);
              }}
            />
          </div>
          <div className="flex gap-2">
            <Button
              type="button"
              variant="outline"
              disabled={busy || !dirty || problems.length > 0}
              onClick={() => {
                void onSave();
              }}
            >
              Save Draft
            </Button>
            <Button
              type="button"
              disabled={busy || archived || problems.length > 0 || autonomousConflict}
              onClick={() => {
                void onPublish();
              }}
            >
              Publish
            </Button>
            {!archived && (
              <Button
                type="button"
                variant="ghost"
                disabled={busy}
                onClick={() => {
                  void onArchive();
                }}
              >
                Archive
              </Button>
            )}
          </div>
        </section>
      )}
    </Page>
  );
}
