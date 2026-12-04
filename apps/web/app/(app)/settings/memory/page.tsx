"use client";

import { MembershipFallback } from "@/components/membership-fallback";
import { Page } from "@/components/ui/page";
import { PageHeader } from "@/components/ui/page-header";
import { MemoryScreen } from "@/features/memory/MemoryScreen";
import { useMembership } from "@/lib/useMembership";

const TITLE = "Memory";
const DESCRIPTION =
  "Short notes Agents keep between runs, such as preferences or facts about people. You can read and delete any note you can see.";

export default function MemoryPage() {
  const session = useMembership();
  if (!session.membership || !session.userId)
    return (
      <MembershipFallback
        session={session}
        title={TITLE}
        description={DESCRIPTION}
        width="narrow"
      />
    );
  return (
    <Page width="narrow">
      <PageHeader title={TITLE} description={DESCRIPTION} />
      <MemoryScreen
        organizationId={session.membership.organization_id}
        role={session.membership.role}
        userId={session.userId}
      />
    </Page>
  );
}
