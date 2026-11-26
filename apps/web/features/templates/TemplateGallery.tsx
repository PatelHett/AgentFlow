"use client";

import Link from "next/link";
import { useCallback, useEffect, useState } from "react";

import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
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
    if (error.code === "clone_rate_limited") return "Too many clones in the last hour.";
    if (error.status === 403) return "Only Editors and above can clone.";
    if (error.status === 404) return "That Template or Project was not found.";
  }
  return "This Template could not be cloned.";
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
      setError(failure ? failure(caught) : "The request failed.");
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

  const list = (title: string, items: TemplateSummary[]) => (
    <section aria-label={title} className="space-y-2">
      <h2 className="text-lg font-medium">{title}</h2>
      {items.length === 0 && <p className="text-sm text-muted-foreground">None yet.</p>}
      <ul className="divide-y rounded-md border">
        {items.map((template) => (
          <li key={`${template.kind}-${template.id}`} className="flex items-start gap-3 p-3">
            <div className="flex-1 space-y-1">
              <p className="font-medium">{template.title}</p>
              {template.description && (
                <p className="text-sm text-muted-foreground">{template.description}</p>
              )}
              {template.requires.tools.length > 0 && (
                <p className="text-xs text-muted-foreground">
                  Needs: {template.requires.tools.join(", ")}
                  {template.requires.connections.length > 0
                    ? `; a ${template.requires.connections.join(", ")} Connection`
                    : ""}
                </p>
              )}
              {template.kind === "organization" && (
                <p className="text-xs text-muted-foreground">
                  {template.published ? "Published" : "Not published"}
                </p>
              )}
            </div>
            <div className="flex flex-wrap gap-2">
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
                        await api.setPublished(organizationId, template.id, !template.published);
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
          </li>
        ))}
      </ul>
    </section>
  );

  return (
    <main className="mx-auto max-w-3xl space-y-6 p-6">
      <header className="space-y-1">
        <Link href="/workflows" className="text-sm text-muted-foreground hover:underline">
          All workflows
        </Link>
        <h1 className="text-2xl font-semibold">Templates</h1>
        <p className="text-sm text-muted-foreground">
          A clone is a fresh copy. Connections are left unbound and nothing runs until you start it.
        </p>
      </header>

      {error && (
        <p role="alert" className="text-sm text-destructive">
          {error}
        </p>
      )}

      {canClone && (
        <div className="space-y-1.5">
          <Label htmlFor="clone-project">Clone into Project</Label>
          <select
            id="clone-project"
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
      )}

      {report && (
        <section aria-label="Clone report" className="space-y-2 rounded-md border p-3 text-sm">
          <p role="status" className="font-medium">
            Cloned as &quot;{report.workflow_name}&quot;.
          </p>
          <ul className="list-disc pl-5">
            {report.items.map((item) => (
              <li key={`${item.kind}-${item.name}`}>{item.message}</li>
            ))}
            {report.items.length === 0 && <li>Nothing is missing.</li>}
          </ul>
          <Link href={`/editor/${organizationId}/${report.workflow_id}`} className="underline">
            Open in the editor
          </Link>
        </section>
      )}

      {templates && list("Built-in Templates", templates.builtin)}
      {templates && list("Organization Templates", templates.organization)}

      {canManage && (
        <section aria-label="Save as Template" className="space-y-2 border-t pt-4">
          <h2 className="text-lg font-medium">Save a workflow as a Template</h2>
          <div className="space-y-1.5">
            <Label htmlFor="template-workflow">Workflow to save</Label>
            <select
              id="template-workflow"
              className="w-full rounded-md border bg-background p-2 text-sm"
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
                    : "The Template could not be saved.",
              );
            }}
          >
            Save as Template
          </Button>
        </section>
      )}
    </main>
  );
}
