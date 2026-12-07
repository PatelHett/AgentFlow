"use client";

import { MembershipFallback } from "@/components/membership-fallback";
import { Page } from "@/components/ui/page";
import { PageHeader } from "@/components/ui/page-header";
import { MembersScreen } from "@/features/members/MembersScreen";
import { useMembership } from "@/lib/useMembership";

const TITLE = "Members";
const DESCRIPTION =
  "Who belongs to this organization and what they can do. Owners and Admins invite people and change roles.";

export default function MembersPage() {
  const session = useMembership();
  if (!session.membership || !session.userId)
    return <MembershipFallback session={session} title={TITLE} description={DESCRIPTION} />;
  return (
    <Page>
      <PageHeader title={TITLE} description={DESCRIPTION} />
      <MembersScreen
        organizationId={session.membership.organization_id}
        role={session.membership.role}
        userId={session.userId}
      />
    </Page>
  );
}
