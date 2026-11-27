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
  logout,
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

  const signOut = async () => {
    await logout();
    router.replace("/login");
  };

  return (
    <main className="mx-auto max-w-2xl space-y-6 p-6">
      <div className="flex items-center justify-between">
        <h1 className="text-2xl font-semibold">Workflows</h1>
        <nav className="flex gap-4 text-sm">
          <Link href="/agents" className="text-muted-foreground hover:underline">
            Agents
          </Link>
          <Link href="/templates" className="text-muted-foreground hover:underline">
            Templates
          </Link>
          <Link href="/import" className="text-muted-foreground hover:underline">
            Import
          </Link>
          <Link href="/settings/llm-providers" className="underline">
            Settings: LLM providers
          </Link>
          <Link href="/settings/connections" className="underline">
            Settings: Gmail connections
          </Link>
          <Link href="/settings/google-app" className="underline">
            Settings: Google app
          </Link>
          <Link href="/settings/memory" className="underline">
            Settings: Memory
          </Link>
          {organizationId && (
            <Link href={`/executions/${organizationId}`} className="underline">
              Execution history
            </Link>
          )}
        </nav>
        <Button
          variant="outline"
          size="sm"
          onClick={() => {
            void signOut();
          }}
        >
          Sign out
        </Button>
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
        <ul aria-label="Workflows" className="divide-y rounded-md border">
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
