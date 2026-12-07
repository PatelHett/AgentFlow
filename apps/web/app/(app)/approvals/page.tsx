"use client";

import { MembershipFallback } from "@/components/membership-fallback";
import { Page } from "@/components/ui/page";
import { PageHeader } from "@/components/ui/page-header";
import { ApprovalsScreen } from "@/features/approvals/ApprovalsScreen";
import { useMembership } from "@/lib/useMembership";

const TITLE = "Approvals";
const DESCRIPTION =
  "Runs that paused for a person to approve a step. Approve or reject here, or open the run to see more.";

export default function ApprovalsPage() {
  const session = useMembership();
  if (!session.membership)
    return <MembershipFallback session={session} title={TITLE} description={DESCRIPTION} />;
  return (
    <Page>
      <PageHeader title={TITLE} description={DESCRIPTION} />
      <ApprovalsScreen
        organizationId={session.membership.organization_id}
        role={session.membership.role}
      />
    </Page>
  );
}
