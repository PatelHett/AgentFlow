"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useState, type SyntheticEvent } from "react";

import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { bundlesApi } from "@/features/bundles/api";
import { ExportButton } from "@/features/bundles/ExportButton";
import {
  ApiError,
  createWorkflow,
  getMe,
  listWorkflows,
  type WorkflowSummary,
} from "@/lib/apiClient";

export default function WorkflowsPage() {
  const router = useRouter();
  const [organizationId, setOrganizationId] = useState<string | null>(null);
  const [workflows, setWorkflows] = useState<WorkflowSummary[] | null>(null);
  const [name, setName] = useState("");
  const [error, setError] = useState("");

  useEffect(() => {
    void (async () => {
      try {
        const me = await getMe();
        const membership = me.memberships[0];
        if (!membership) {
          setError("You are not a member of any organization.");
          return;
        }
        setOrganizationId(membership.organization_id);
        setWorkflows(await listWorkflows(membership.organization_id));
      } catch (caught) {
        if (caught instanceof ApiError && caught.status === 401) router.replace("/login");
        else setError("Workflows could not be loaded.");
      }
    })();
  }, [router]);

  const create = async (event: SyntheticEvent) => {
    event.preventDefault();
    if (!organizationId || !name.trim()) return;
    try {
      const workflow = await createWorkflow(organizationId, name.trim());
      router.push(`/editor/${organizationId}/${workflow.id}`);
    } catch {
      setError("The workflow could not be created (names must be unique).");
    }
  };

  return (
    <main className="mx-auto max-w-3xl space-y-6 p-8">
      <div className="flex items-center justify-between">
        <h1 className="text-2xl font-semibold tracking-tight">Workflows</h1>
      </div>
      {error && (
        <p role="alert" className="text-sm text-destructive">
          {error}
        </p>
      )}
      <form
        onSubmit={(event) => {
          void create(event);
        }}
        className="flex items-end gap-2"
      >
        <div className="flex-1 space-y-1.5">
          <Label htmlFor="workflow-name">New workflow name</Label>
          <Input
            id="workflow-name"
            value={name}
            onChange={(event) => {
              setName(event.target.value);
            }}
          />
        </div>
        <Button type="submit">Create workflow</Button>
      </form>
      {workflows !== null && (
        <ul aria-label="Workflows" className="divide-y rounded-lg border bg-card shadow-sm">
          {workflows.length === 0 && (
            <li className="p-3 text-sm text-muted-foreground">No workflows yet.</li>
          )}
          {workflows.map((workflow) => (
            <li key={workflow.id} className="flex items-center justify-between pr-3">
              <Link
                href={`/editor/${organizationId ?? ""}/${workflow.id}`}
                className="block flex-1 p-3 hover:bg-accent"
              >
                {workflow.name}
              </Link>
              {organizationId && (
                <ExportButton
                  organizationId={organizationId}
                  workflowId={workflow.id}
                  name={workflow.name}
                  api={bundlesApi}
                />
              )}
            </li>
          ))}
        </ul>
      )}
    </main>
  );
}
