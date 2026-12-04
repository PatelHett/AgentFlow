"use client";

import { MembershipFallback } from "@/components/membership-fallback";
import { templatesApi } from "@/features/bundles/api";
import { TemplateGallery } from "@/features/templates/TemplateGallery";
import { useMembership } from "@/lib/useMembership";

export default function TemplatesPage() {
  const session = useMembership();
  if (!session.membership) return <MembershipFallback session={session} title="Templates" />;
  return (
    <TemplateGallery
      organizationId={session.membership.organization_id}
      role={session.membership.role}
      api={templatesApi}
    />
  );
}
