"use client";

import { Bot, ChevronRight, Plus } from "lucide-react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useRef, useState, type SyntheticEvent } from "react";

import { Alert } from "@/components/ui/alert";
import { StatusPill } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { EmptyState } from "@/components/ui/empty-state";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Page } from "@/components/ui/page";
import { PageHeader } from "@/components/ui/page-header";
import { SkeletonList } from "@/components/ui/skeleton";
import { AgentApiError, createAgent, listAgents, type AgentDto } from "@/features/agents/agentApi";
import { newSettings } from "@/features/agents/model";
import { ApiError } from "@/lib/apiClient";
import { useMembership } from "@/lib/useMembership";

export default function AgentsPage() {
  const router = useRouter();
  const session = useMembership();
  const organizationId = session.membership?.organization_id ?? null;
  const [agents, setAgents] = useState<AgentDto[] | null>(null);
  const [loadFailed, setLoadFailed] = useState(false);
  const [name, setName] = useState("");
  const [error, setError] = useState("");
  const nameInput = useRef<HTMLInputElement>(null);

  const [attempt, setAttempt] = useState(0);
  const retryList = () => {
    setLoadFailed(false);
    setAttempt((n) => n + 1);
  };

  useEffect(() => {
    if (!organizationId) return;
    const live = { cancelled: false };
    listAgents(organizationId).then(
      (list) => {
        if (!live.cancelled) setAgents(list);
      },
      (caught: unknown) => {
        if (live.cancelled) return;
        if (caught instanceof ApiError && caught.status === 401) router.replace("/login");
        else setLoadFailed(true);
      },
    );
    return () => {
      live.cancelled = true;
    };
  }, [organizationId, router, attempt]);

  const create = async (event: SyntheticEvent) => {
    event.preventDefault();
    if (!organizationId || !name.trim()) return;
    setError("");
    try {
      const agent = await createAgent(organizationId, newSettings(name.trim()));
      router.push(`/agents/${organizationId}/${agent.id}`);
    } catch (caught) {
      setError(
        caught instanceof AgentApiError && caught.status === 403
          ? "Your role cannot create Agents. Ask an Editor, Admin or Owner to create it, or to give you the Editor role."
          : "That Agent could not be created. Names must be unique: choose a different name and try again.",
      );
    }
  };

  const failed = session.status === "error" || loadFailed;

  return (
    <Page>
      <PageHeader
        title="Agents"
        description="Reusable AI helpers with their own prompt, model and tool permissions. Add one to a workflow with an Agent step."
      />

      {organizationId && (
        <Card>
          <form
            onSubmit={(event) => {
              void create(event);
            }}
            className="flex flex-col gap-3 p-4 sm:flex-row sm:items-end"
          >
            <div className="flex-1 space-y-1.5">
              <Label htmlFor="agent-new-name">New Agent name</Label>
              <Input
                id="agent-new-name"
                ref={nameInput}
                placeholder="For example: Support triage"
                value={name}
                onChange={(event) => {
                  setName(event.target.value);
                }}
              />
            </div>
            <Button type="submit" disabled={!name.trim()}>
              <Plus aria-hidden="true" />
              Create Agent
            </Button>
          </form>
        </Card>
      )}

      {error && <Alert tone="danger">{error}</Alert>}

      {failed && (
        <Alert
          tone="danger"
          title="Agents could not be loaded"
          action={
            <Button
              size="sm"
              variant="outline"
              onClick={() => {
                if (session.status === "error") session.retry();
                else retryList();
              }}
            >
              Try again
            </Button>
          }
        >
          {session.status === "error" ? session.error : "Check your connection, then try again."}
        </Alert>
      )}

      {agents === null && !failed && <SkeletonList rows={3} label="Loading agents" />}

      {agents !== null &&
        (agents.length === 0 ? (
          <EmptyState
            icon={Bot}
            title="No Agents yet"
            description="An Agent answers with a model you choose and can only use the tools you allow. Name your first one to get started."
            action={
              <Button
                type="button"
                onClick={() => {
                  nameInput.current?.focus();
                }}
              >
                <Plus aria-hidden="true" />
                Create an Agent
              </Button>
            }
          />
        ) : (
          <ul
            aria-label="Agents"
            className="divide-y overflow-hidden rounded-xl border bg-card shadow-sm"
          >
            {agents.map((agent) => (
              <li key={agent.id}>
                <Link
                  href={`/agents/${organizationId ?? ""}/${agent.id}`}
                  className="flex items-center gap-3 px-4 py-3.5 transition-colors hover:bg-muted/40 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring"
                >
                  <span
                    aria-hidden="true"
                    className="flex size-9 shrink-0 items-center justify-center rounded-lg bg-violet-500/10 text-violet-600 dark:text-violet-400"
                  >
                    <Bot className="size-4" />
                  </span>
                  <span className="min-w-0 flex-1 truncate text-sm font-medium">{agent.name}</span>
                  {agent.latest_version === null ? (
                    <StatusPill tone="neutral">draft</StatusPill>
                  ) : (
                    <StatusPill tone="success">{`v${String(agent.latest_version)}`}</StatusPill>
                  )}
                  <ChevronRight aria-hidden="true" className="size-4 text-muted-foreground/60" />
                </Link>
              </li>
            ))}
          </ul>
        ))}
    </Page>
  );
}
