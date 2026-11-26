"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useState, type SyntheticEvent } from "react";

import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { AgentApiError, createAgent, listAgents, type AgentDto } from "@/features/agents/agentApi";
import { newSettings } from "@/features/agents/model";
import { ApiError, getMe } from "@/lib/apiClient";

export default function AgentsPage() {
  const router = useRouter();
  const [organizationId, setOrganizationId] = useState<string | null>(null);
  const [agents, setAgents] = useState<AgentDto[] | null>(null);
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
        setAgents(await listAgents(membership.organization_id));
      } catch (caught) {
        if (caught instanceof ApiError && caught.status === 401) router.replace("/login");
        else setError("Agents could not be loaded.");
      }
    })();
  }, [router]);

  const create = async (event: SyntheticEvent) => {
    event.preventDefault();
    if (!organizationId || !name.trim()) return;
    try {
      const agent = await createAgent(organizationId, newSettings(name.trim()));
      router.push(`/agents/${organizationId}/${agent.id}`);
    } catch (caught) {
      setError(
        caught instanceof AgentApiError && caught.status === 403
          ? "Your role cannot create Agents: ask an Editor, Admin or Owner."
          : "The Agent could not be created (names must be unique).",
      );
    }
  };

  return (
    <main className="mx-auto max-w-2xl space-y-6 p-6">
      <div className="flex items-center justify-between">
        <h1 className="text-2xl font-semibold">Agents</h1>
        <Link href="/workflows" className="text-sm text-muted-foreground hover:underline">
          Workflows
        </Link>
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
          <Label htmlFor="agent-new-name">New Agent name</Label>
          <Input
            id="agent-new-name"
            value={name}
            onChange={(event) => {
              setName(event.target.value);
            }}
          />
        </div>
        <Button type="submit">Create Agent</Button>
      </form>
      {agents !== null && (
        <ul aria-label="Agents" className="divide-y rounded-md border">
          {agents.length === 0 && (
            <li className="p-3 text-sm text-muted-foreground">No Agents yet.</li>
          )}
          {agents.map((agent) => (
            <li key={agent.id}>
              <Link
                href={`/agents/${organizationId ?? ""}/${agent.id}`}
                className="block p-3 hover:bg-accent"
              >
                {agent.name}
                <span className="ml-2 text-xs text-muted-foreground">
                  {agent.latest_version === null ? "draft" : `v${String(agent.latest_version)}`}
                </span>
              </Link>
            </li>
          ))}
        </ul>
      )}
    </main>
  );
}
