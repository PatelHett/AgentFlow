import { Alert } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Page } from "@/components/ui/page";
import { PageHeader } from "@/components/ui/page-header";
import { SkeletonList } from "@/components/ui/skeleton";
import type { MembershipState } from "@/lib/useMembership";

/**
 * What a page shows before its organization is known: its header over placeholder rows, or the
 * reason it could not load with a Try again button.
 */
export function MembershipFallback({
  session,
  title,
  description,
  width,
}: {
  session: MembershipState;
  title: string;
  description?: string;
  width?: "narrow" | "default" | "wide";
}) {
  return (
    <Page width={width}>
      <PageHeader title={title} description={description} />
      {session.status === "error" ? (
        <Alert
          tone="danger"
          title="This page could not be loaded"
          action={
            <Button size="sm" variant="outline" onClick={session.retry}>
              Try again
            </Button>
          }
        >
          {session.error}
        </Alert>
      ) : (
        <SkeletonList rows={3} label={`Loading ${title.toLowerCase()}`} />
      )}
    </Page>
  );
}
