"use client";

import { MembershipFallback } from "@/components/membership-fallback";
import { listExecutions } from "@/features/executions/api";
import {
  WorkflowsScreen,
  type LastRun,
  type WorkflowsApi,
} from "@/features/workflows/WorkflowsScreen";
import { createWorkflow, deleteWorkflow, listWorkflows, restoreWorkflow } from "@/lib/apiClient";
import { useMembership } from "@/lib/useMembership";

const workflowsApi: WorkflowsApi = {
  list: (organizationId) => listWorkflows(organizationId),
  create: createWorkflow,
  remove: deleteWorkflow,
  async restore(organizationId, workflowId) {
    await restoreWorkflow(organizationId, workflowId);
  },
  async listDeleted(organizationId) {
    const all = await listWorkflows(organizationId, { includeArchived: true });
    return all.filter((w) => w.archived_at !== null);
  },
  async lastRuns(organizationId) {
    // One page of the most recent Executions; the first one seen per workflow is its last run.
    const page = await listExecutions(organizationId, { cursor: null });
    const runs = new Map<string, LastRun>();
    for (const execution of page.items) {
      if (!runs.has(execution.workflow_id)) {
        runs.set(execution.workflow_id, {
          status: execution.status,
          at: execution.started_at ?? execution.created_at,
        });
      }
    }
    return runs;
  },
};

export default function WorkflowsPage() {
  const session = useMembership();
  if (!session.membership) return <MembershipFallback session={session} title="Workflows" />;
  return <WorkflowsScreen organizationId={session.membership.organization_id} api={workflowsApi} />;
}
