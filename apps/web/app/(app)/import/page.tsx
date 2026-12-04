"use client";

import { MembershipFallback } from "@/components/membership-fallback";
import { bundlesApi } from "@/features/bundles/api";
import { ImportScreen } from "@/features/bundles/ImportScreen";
import { useMembership } from "@/lib/useMembership";

export default function ImportPage() {
  const session = useMembership();
  if (!session.membership)
    return <MembershipFallback session={session} title="Import a workflow" width="narrow" />;
  return <ImportScreen organizationId={session.membership.organization_id} api={bundlesApi} />;
}
