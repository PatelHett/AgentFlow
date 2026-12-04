"use client";

import { ArrowRight, CheckCircle2, Copy, LayoutTemplate } from "lucide-react";
import Link from "next/link";
import { useCallback, useEffect, useState } from "react";

import { Alert } from "@/components/ui/alert";
import { StatusPill } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardFooter, CardHeader } from "@/components/ui/card";
import { EmptyState } from "@/components/ui/empty-state";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Page } from "@/components/ui/page";
import { PageHeader } from "@/components/ui/page-header";
import { SkeletonList } from "@/components/ui/skeleton";
import {
  BundleApiError,
  type CloneReport,
  type ProjectDto,
  type TemplateList,
  type TemplateSummary,
  type TemplatesApi,
} from "@/features/bundles/api";

const CLONE_ROLES = new Set(["editor", "admin", "owner"]);
const MANAGE_ROLES = new Set(["admin", "owner"]);

function cloneMessage(error: unknown): string {
  if (error instanceof BundleApiError) {
    if (error.code === "clone_validation_failed")
      return "This Template could not be cloned: it did not pass validation.";
    if (error.code === "template_corrupt") return "This Template is unavailable.";
    if (error.code === "clone_rate_limited")
      return "Too many clones in the last hour. Try again later.";
    if (error.status === 403) return "Only Editors, Admins and Owners can clone a Template.";
    if (error.status === 404) return "That Template or Project was not found.";
  }
  return "This Template could not be cloned. Try again in a moment.";
}

export function TemplateGallery({
  organizationId,
  role,
  api,
}: {
  organizationId: string;
  role: string;
  api: TemplatesApi;
}) {
  const [templates, setTemplates] = useState<TemplateList | null>(null);
  const [projects, setProjects] = useState<ProjectDto[]>([]);
  const [projectId, setProjectId] = useState("");
  const [workflows, setWorkflows] = useState<{ id: string; name: string }[]>([]);
  const [workflowId, setWorkflowId] = useState("");
  const [name, setName] = useState("");
  const [report, setReport] = useState<CloneReport | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const canClone = CLONE_ROLES.has(role);
  const canManage = MANAGE_ROLES.has(role);

  const refresh = useCallback(async () => {
    setTemplates(await api.list(organizationId));
  }, [api, organizationId]);

  useEffect(() => {
    void api.list(organizationId).then(setTemplates);
    if (CLONE_ROLES.has(role)) {
      void api.listProjects(organizationId).then((list) => {
        setProjects(list);
        setProjectId(list[0]?.id ?? "");
      });
    }
    if (MANAGE_ROLES.has(role)) {
      void api.listWorkflows(organizationId).then(setWorkflows);
    }
  }, [api, organizationId, role]);

  const run = async (action: () => Promise<void>, failure?: (e: unknown) => string) => {
    setBusy(true);
    setError("");
    try {
      await action();
    } catch (caught) {
      setError(failure ? failure(caught) : "That did not work. Try again in a moment.");
    } finally {
      setBusy(false);
    }
  };

  const clone = (template: TemplateSummary) =>
    run(async () => {
      setReport(null);
      setReport(
        template.kind === "built-in"
          ? await api.cloneBuiltin(organizationId, template.id, projectId)
          : await api.cloneOrganization(organizationId, template.id, projectId),
      );
    }, cloneMessage);

  const list = (title: string, description: string, items: TemplateSummary[]) => (
    <section aria-label={title} className="space-y-3">
      <div>
        <h2 className="text-base font-semibold tracking-tight">{title}</h2>
        <p className="text-sm text-muted-foreground">{description}</p>
      </div>
      {items.length === 0 && (
        <EmptyState
          icon={LayoutTemplate}
          title="None yet"
          description={
            canManage
              ? "Save one of your workflows as a Template below to share it with your team."
              : "Admins and Owners can save a workflow as a Template for the team."
          }
        />
      )}
      {items.length > 0 && (
        <ul className="grid gap-3 sm:grid-cols-2">
          {items.map((template) => (
            <li
              key={`${template.kind}-${template.id}`}
              className="flex flex-col gap-3 rounded-xl border bg-card p-4 shadow-sm transition-shadow hover:shadow-md"
            >
              <div className="flex items-start gap-3">
                <span
                  aria-hidden="true"
                  className="flex size-9 shrink-0 items-center justify-center rounded-lg bg-indigo-500/10 text-indigo-600 dark:text-indigo-400"
                >
                  <LayoutTemplate className="size-4" />
                </span>
                <div className="min-w-0 flex-1 space-y-1">
                  <div className="flex flex-wrap items-center gap-2">
                    <p className="font-medium">{template.title}</p>
                    {template.kind === "organization" && (
                      <StatusPill tone={template.published ? "success" : "neutral"}>
                        {template.published ? "Published" : "Not published"}
                      </StatusPill>
                    )}
                  </div>
                  {template.description && (
                    <p className="text-sm text-muted-foreground">{template.description}</p>
                  )}
                </div>
              </div>
              {template.requires.tools.length > 0 && (
                <p className="text-xs text-muted-foreground">
                  Needs: {template.requires.tools.join(", ")}
                  {template.requires.connections.length > 0
                    ? `; a ${template.requires.connections.join(", ")} Connection`
                    : ""}
                </p>
              )}
              {(canClone || (canManage && template.kind === "organization")) && (
                <div className="mt-auto flex flex-wrap gap-2 border-t pt-3">
                  {canClone && (
                    <Button
                      type="button"
                      size="sm"
                      aria-label={`Clone ${template.title}`}
                      disabled={busy || !projectId}
                      onClick={() => {
                        void clone(template);
                      }}
                    >
                      <Copy aria-hidden="true" />
                      Clone
                    </Button>
                  )}
                  {canManage && template.kind === "organization" && (
                    <>
                      <Button
                        type="button"
                        size="sm"
                        variant="outline"
                        aria-label={`${template.published ? "Unpublish" : "Publish"} ${template.title}`}
                        disabled={busy}
                        onClick={() => {
                          void run(async () => {
                            await api.setPublished(
                              organizationId,
                              template.id,
                              !template.published,
                            );
                            await refresh();
                          });
                        }}
                      >
                        {template.published ? "Unpublish" : "Publish"}
                      </Button>
                      <Button
                        type="button"
                        size="sm"
                        variant="ghost"
                        aria-label={`Delete ${template.title}`}
                        disabled={busy}
                        onClick={() => {
                          void run(async () => {
                            await api.remove(organizationId, template.id);
                            await refresh();
                          });
                        }}
                      >
                        Delete
                      </Button>
                    </>
                  )}
                </div>
              )}
            </li>
          ))}
        </ul>
      )}
    </section>
  );

  return (
    <Page>
      <PageHeader
        title="Templates"
        description="Ready-made workflows to start from. A clone is your own fresh copy: Connections are left unbound and nothing runs until you start it."
        actions={
          canClone ? (
            <div className="flex items-center gap-2 text-sm">
              <Label htmlFor="clone-project" className="text-muted-foreground">
                Clone into Project
              </Label>
              <select
                id="clone-project"
                className="select-field"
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
          ) : undefined
        }
      />

      {error && <Alert tone="danger">{error}</Alert>}

      {report && (
        <Card aria-label="Clone report">
          <CardContent className="space-y-3 text-sm">
            <p role="status" className="flex items-center gap-2 font-medium">
              <CheckCircle2
                aria-hidden="true"
                className="size-4 text-emerald-600 dark:text-emerald-400"
              />
              Cloned as &quot;{report.workflow_name}&quot;.
            </p>
            <div>
              <p className="text-muted-foreground">Before it can run:</p>
              <ul className="mt-1 list-disc space-y-0.5 pl-5">
                {report.items.map((item) => (
                  <li key={`${item.kind}-${item.name}`}>{item.message}</li>
                ))}
                {report.items.length === 0 && <li>Nothing is missing.</li>}
              </ul>
            </div>
            <Button asChild size="sm">
              <Link href={`/editor/${organizationId}/${report.workflow_id}`}>
                Open in the editor
                <ArrowRight aria-hidden="true" />
              </Link>
            </Button>
          </CardContent>
        </Card>
      )}

      {templates === null && <SkeletonList rows={3} label="Loading templates" />}
      {templates &&
        list(
          "Built-in Templates",
          "Made by the AgentFlow team for common jobs.",
          templates.builtin,
        )}
      {templates &&
        list(
          "Organization Templates",
          "Saved by your team from their own workflows.",
          templates.organization,
        )}

      {canManage && (
        <Card aria-label="Save as Template">
          <CardHeader
            title="Save a workflow as a Template"
            description="Your team can then start from a copy of it. Values that look like secrets are refused."
          />
          <CardContent className="grid gap-4 sm:grid-cols-2">
            <div className="space-y-1.5">
              <Label htmlFor="template-workflow">Workflow to save</Label>
              <select
                id="template-workflow"
                className="select-field w-full"
                value={workflowId}
                onChange={(event) => {
                  setWorkflowId(event.target.value);
                }}
              >
                <option value="">Choose a workflow</option>
                {workflows.map((workflow) => (
                  <option key={workflow.id} value={workflow.id}>
                    {workflow.name}
                  </option>
                ))}
              </select>
            </div>
            <div className="space-y-1.5">
              <Label htmlFor="template-name">Template name</Label>
              <Input
                id="template-name"
                value={name}
                onChange={(event) => {
                  setName(event.target.value);
                }}
              />
            </div>
          </CardContent>
          <CardFooter>
            <Button
              type="button"
              disabled={busy || !workflowId || !name.trim()}
              onClick={() => {
                void run(
                  async () => {
                    await api.create(organizationId, {
                      workflow_id: workflowId,
                      name: name.trim(),
                      description: "",
                    });
                    setName("");
                    await refresh();
                  },
                  (e) =>
                    e instanceof BundleApiError && e.code === "template_contains_secret"
                      ? "Not saved: a value looks like a secret. Remove it from the workflow first."
                      : "The Template could not be saved. Try again in a moment.",
                );
              }}
            >
              Save as Template
            </Button>
          </CardFooter>
        </Card>
      )}
    </Page>
  );
}
