"use client";

import Link from "next/link";
import { useEffect, useState, type ChangeEvent } from "react";

import { Button } from "@/components/ui/button";
import { Label } from "@/components/ui/label";

import {
  BundleApiError,
  type BundleIssue,
  type BundlesApi,
  type FinishResult,
  type ImportResult,
  type ProjectDto,
} from "./api";

/** Plain-language reasons. Nothing from the file is ever echoed: codes and paths only. */
export function importMessage(error: unknown): string {
  if (!(error instanceof BundleApiError)) return "The import failed.";
  switch (error.code) {
    case "bundle_too_large":
      return "The file is larger than 1 MiB.";
    case "bundle_malformed":
      return "This file is not a valid Bundle.";
    case "bundle_schema_invalid":
      return `The file does not match the Bundle format${
        error.paths.length > 0 ? ` (at ${error.paths.join(", ")})` : ""
      }.`;
    case "bundle_version_unsupported":
      return "This Bundle version is not supported.";
    case "bundle_limit_exceeded":
      return "The Bundle has more Nodes, Agents or text than the limits allow.";
    case "bundle_integrity_mismatch":
      return "The file was changed or damaged after export.";
    case "bundle_validation_failed":
      return "The Bundle did not pass validation.";
    case "import_rate_limited":
      return "Too many imports in the last hour. Try again later.";
    default:
      if (error.status === 403) return "Only Editors and above can import.";
      if (error.status === 404) return "That Project was not found.";
      return "The import failed.";
  }
}

interface AgentState {
  prompt: string | null;
  confirmed: boolean;
  published: boolean;
}

export function ImportScreen({ organizationId, api }: { organizationId: string; api: BundlesApi }) {
  const [projects, setProjects] = useState<ProjectDto[]>([]);
  const [projectId, setProjectId] = useState("");
  const [text, setText] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [issues, setIssues] = useState<BundleIssue[]>([]);
  const [result, setResult] = useState<ImportResult | null>(null);
  const [agents, setAgents] = useState<Record<string, AgentState>>({});
  const [finished, setFinished] = useState<FinishResult | null>(null);

  useEffect(() => {
    void api.listProjects(organizationId).then((list) => {
      setProjects(list);
      setProjectId(list[0]?.id ?? "");
    });
  }, [api, organizationId]);

  const onFile = async (event: ChangeEvent<HTMLInputElement>) => {
    const file = event.target.files?.[0];
    setText(file ? await file.text() : null);
  };

  const run = async (action: () => Promise<void>) => {
    setBusy(true);
    setError("");
    setIssues([]);
    try {
      await action();
    } catch (caught) {
      setError(importMessage(caught));
      if (caught instanceof BundleApiError) setIssues(caught.issues);
    } finally {
      setBusy(false);
    }
  };

  const onImport = () =>
    run(async () => {
      if (text === null || !projectId) return;
      const imported = await api.importBundle(organizationId, projectId, text);
      setResult(imported);
      setFinished(null);
      setAgents(
        Object.fromEntries(
          imported.agents.map((a) => [
            a.agent_id,
            { prompt: null, confirmed: false, published: a.status === "published" },
          ]),
        ),
      );
    });

  const patch = (agentId: string, change: Partial<AgentState>) => {
    setAgents((current) => ({
      ...current,
      [agentId]: { ...(current[agentId] as AgentState), ...change },
    }));
  };

  const readPrompt = (agentId: string) =>
    run(async () => {
      const found = await api.agentPrompt(organizationId, agentId);
      patch(agentId, { prompt: found.system_prompt });
    });

  const publish = (agentId: string) =>
    run(async () => {
      await api.publishImportedAgent(organizationId, agentId);
      patch(agentId, { published: true });
    });

  const finish = () =>
    run(async () => {
      if (!result) return;
      setFinished(await api.finishImport(organizationId, result.import_id));
    });

  const allPublished =
    result !== null && result.agents.every((a) => agents[a.agent_id]?.published === true);

  return (
    <main className="mx-auto max-w-2xl space-y-6 p-6">
      <header className="space-y-1">
        <Link href="/workflows" className="text-sm text-muted-foreground hover:underline">
          All workflows
        </Link>
        <h1 className="text-2xl font-semibold">Import a workflow</h1>
        <p className="text-sm text-muted-foreground">
          An imported file is untrusted: its prompts were written by someone else. Nothing runs and
          nothing is published by the import. A matching hash only shows the file was not damaged;
          it does not show who made it.
        </p>
      </header>

      {error && (
        <div role="alert" className="space-y-1 text-sm text-destructive">
          <p>{error}</p>
          {issues.length > 0 && (
            <ul className="list-disc pl-5">
              {issues.map((issue, index) => (
                <li key={`${issue.code}-${String(index)}`}>
                  {issue.code}: {issue.message}
                </li>
              ))}
            </ul>
          )}
        </div>
      )}

      <section className="space-y-3">
        <div className="space-y-1.5">
          <Label htmlFor="import-project">Project</Label>
          <select
            id="import-project"
            className="w-full rounded-md border bg-background p-2 text-sm"
            value={projectId}
            onChange={(event) => {
              setProjectId(event.target.value);
            }}
          >
            {projects.map((project) => (
              <option key={project.id} value={project.id}>
                {project.name}
              </option>
            ))}
          </select>
        </div>
        <div className="space-y-1.5">
          <Label htmlFor="import-file">Bundle file</Label>
          <input
            id="import-file"
            type="file"
            accept="application/json,.json"
            onChange={(event) => {
              void onFile(event);
            }}
          />
        </div>
        <Button
          type="button"
          disabled={busy || text === null || !projectId}
          onClick={() => {
            void onImport();
          }}
        >
          Import
        </Button>
      </section>

      {result && (
        <section aria-label="Import result" className="space-y-4 border-t pt-4">
          <p role="status">Imported as &quot;{result.workflow_name}&quot;.</p>

          <div className="space-y-3">
            <h2 className="text-lg font-medium">Review the imported Agents</h2>
            <p className="text-sm text-muted-foreground">
              Imported Agents are Drafts flagged &quot;imported, review before running&quot;. Read
              each prompt, confirm, and publish it. The workflow is saved when you finish.
            </p>
            <ul className="space-y-3">
              {result.agents.map((agent) => {
                const state = agents[agent.agent_id];
                return (
                  <li key={agent.agent_id} className="space-y-2 rounded-md border p-3">
                    <p className="font-medium">
                      {agent.name}{" "}
                      <span className="text-sm text-muted-foreground">
                        {state?.published
                          ? "(published)"
                          : "(draft, imported, review before running)"}
                      </span>
                    </p>
                    {!state?.published && (
                      <>
                        <Button
                          type="button"
                          variant="outline"
                          size="sm"
                          aria-label={`Read prompt of ${agent.name}`}
                          disabled={busy}
                          onClick={() => {
                            void readPrompt(agent.agent_id);
                          }}
                        >
                          Read prompt
                        </Button>
                        {state?.prompt != null && (
                          <pre className="max-h-64 overflow-auto whitespace-pre-wrap rounded bg-muted p-2 text-xs">
                            {state.prompt}
                          </pre>
                        )}
                        <label className="flex items-center gap-2 text-sm">
                          <input
                            type="checkbox"
                            aria-label={`I have read the prompt of ${agent.name}`}
                            checked={state?.confirmed ?? false}
                            disabled={state?.prompt == null}
                            onChange={(event) => {
                              patch(agent.agent_id, { confirmed: event.target.checked });
                            }}
                          />
                          I have read this prompt
                        </label>
                        <Button
                          type="button"
                          size="sm"
                          aria-label={`Publish ${agent.name}`}
                          disabled={busy || !state?.confirmed}
                          onClick={() => {
                            void publish(agent.agent_id);
                          }}
                        >
                          Publish
                        </Button>
                      </>
                    )}
                  </li>
                );
              })}
            </ul>
            <Button
              type="button"
              disabled={busy || !allPublished || finished !== null}
              onClick={() => {
                void finish();
              }}
            >
              Finish import
            </Button>
            {finished && (
              <p role="status">
                Workflow Version {String(finished.version_number)} saved.{" "}
                <Link
                  href={`/editor/${organizationId}/${result.workflow_id}`}
                  className="underline"
                >
                  Open in the editor
                </Link>
              </p>
            )}
          </div>

          <div className="space-y-2 text-sm">
            <h2 className="text-lg font-medium">Still to do</h2>
            <ul className="list-disc pl-5">
              {result.unbound_connections.map((c) => (
                <li key={c.node_id}>
                  {c.label}: bind one of your own Connections ({c.needs}).
                </li>
              ))}
              {result.tools_not_granted.length > 0 && (
                <li>
                  Tools not granted to your organization: {result.tools_not_granted.join(", ")}. Ask
                  an Admin or Owner to Grant them.
                </li>
              )}
              {result.unbound_connections.length === 0 && result.tools_not_granted.length === 0 && (
                <li>Nothing.</li>
              )}
            </ul>
            {result.warnings.length > 0 && (
              <ul className="list-disc pl-5 text-muted-foreground">
                {result.warnings.map((w, index) => (
                  <li key={`${w.code}-${String(index)}`}>{w.message}</li>
                ))}
              </ul>
            )}
          </div>
        </section>
      )}
    </main>
  );
}
