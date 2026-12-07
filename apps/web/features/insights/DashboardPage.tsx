"use client";

import { MembershipFallback } from "@/components/membership-fallback";
import { listWorkflowNames } from "@/features/executions/api";
import { useMembership } from "@/lib/useMembership";

import { getInsight } from "./api";
import { DashboardScreen, type DashboardApi } from "./DashboardScreen";

const dashboardApi: DashboardApi = { insight: getInsight, workflowNames: listWorkflowNames };

export function DashboardPage({ initialQuery }: { initialQuery: string }) {
  const session = useMembership();
  if (!session.membership) return <MembershipFallback session={session} title="Dashboard" />;
  return (
    <DashboardScreen
      organizationId={session.membership.organization_id}
      initialQuery={initialQuery}
      api={dashboardApi}
    />
  );
}
