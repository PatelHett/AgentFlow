"use client";

import { KeyRound } from "lucide-react";
import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { Suspense } from "react";

import { MembershipFallback } from "@/components/membership-fallback";
import { Button } from "@/components/ui/button";
import { Page } from "@/components/ui/page";
import { PageHeader } from "@/components/ui/page-header";
import { ConnectionsScreen } from "@/features/connections/ConnectionsScreen";
import { useMembership } from "@/lib/useMembership";

const TITLE = "Gmail connections";
const DESCRIPTION = "Connect your own Gmail so your workflows can read your mail.";

function ConnectionsPage() {
  const params = useSearchParams();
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

  const { role } = session.membership;
  const isAdmin = role === "admin" || role === "owner";
  return (
    <Page width="narrow">
      <PageHeader
        title={TITLE}
        description={DESCRIPTION}
        actions={
          isAdmin && (
            <Button asChild variant="outline">
              <Link href="/settings/google-app">
                <KeyRound aria-hidden="true" />
                Google app settings
              </Link>
            </Button>
          )
        }
      />
      <ConnectionsScreen
        organizationId={session.membership.organization_id}
        role={role}
        connected={params.get("connected")}
        error={params.get("error")}
      />
    </Page>
  );
}

export default function ConnectionsRoute() {
  return (
    <Suspense>
      <ConnectionsPage />
    </Suspense>
  );
}
