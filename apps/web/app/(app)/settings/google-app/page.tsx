"use client";

import { Mail } from "lucide-react";
import Link from "next/link";

import { MembershipFallback } from "@/components/membership-fallback";
import { Button } from "@/components/ui/button";
import { Page } from "@/components/ui/page";
import { PageHeader } from "@/components/ui/page-header";
import { GoogleAppScreen } from "@/features/connections/GoogleAppScreen";
import { useMembership } from "@/lib/useMembership";

const TITLE = "Google app";
const DESCRIPTION =
  "One Google OAuth app for the whole organization. Every member then connects their own Gmail with the Connect Gmail button; no one needs Google credentials of their own.";

export default function GoogleAppPage() {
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
      <PageHeader
        title={TITLE}
        description={DESCRIPTION}
        actions={
          <Button asChild variant="outline">
            <Link href="/settings/connections">
              <Mail aria-hidden="true" />
              Gmail connections
            </Link>
          </Button>
        }
      />
      <GoogleAppScreen
        organizationId={session.membership.organization_id}
        role={session.membership.role}
        defaultOrigin={typeof window === "undefined" ? "" : window.location.origin}
      />
    </Page>
  );
}
