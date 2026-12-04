"use client";

import { MembershipFallback } from "@/components/membership-fallback";
import { Page } from "@/components/ui/page";
import { PageHeader } from "@/components/ui/page-header";
import { LlmProvidersScreen } from "@/features/llm-providers/LlmProvidersScreen";
import { useMembership } from "@/lib/useMembership";

const TITLE = "LLM providers";
const DESCRIPTION =
  "The AI models your Agents and the workflow generator use. API keys are stored encrypted and never shown again after saving.";

export default function LlmProvidersPage() {
  const session = useMembership();
  if (!session.membership)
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
      <LlmProvidersScreen
        organizationId={session.membership.organization_id}
        role={session.membership.role}
      />
    </Page>
  );
}
