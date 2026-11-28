"use client";

import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { Suspense, useEffect, useState } from "react";

import { ApiError, getMe, type Membership } from "@/lib/apiClient";
import { ConnectionsScreen } from "@/features/connections/ConnectionsScreen";

function ConnectionsPage() {
  const router = useRouter();
  const params = useSearchParams();
  const [membership, setMembership] = useState<Membership | null>(null);
  const [error, setError] = useState("");

  useEffect(() => {
    void (async () => {
      try {
        const first = (await getMe()).memberships[0];
        if (first) setMembership(first);
        else setError("You are not a member of any organization.");
      } catch (caught) {
        if (caught instanceof ApiError && caught.status === 401) router.replace("/login");
        else setError("Settings could not be loaded.");
      }
    })();
  }, [router]);

  const isAdmin = membership?.role === "admin" || membership?.role === "owner";
  return (
    <main className="mx-auto max-w-3xl space-y-6 p-8">
      <div className="flex items-start justify-between gap-4">
        <div>
          <h1 className="text-2xl font-semibold tracking-tight">Gmail connections</h1>
          <p className="text-sm text-muted-foreground">
            Connect your own Gmail so your workflows can read your mail.
          </p>
        </div>
        {isAdmin && (
          <Link
            href="/settings/google-app"
            className="shrink-0 rounded-md border px-3 py-1.5 text-sm font-medium hover:bg-accent"
          >
            Google app settings
          </Link>
        )}
      </div>
      {error && (
        <p role="alert" className="text-sm text-destructive">
          {error}
        </p>
      )}
      {membership && (
        <ConnectionsScreen
          organizationId={membership.organization_id}
          role={membership.role}
          connected={params.get("connected")}
          error={params.get("error")}
        />
      )}
    </main>
  );
}

export default function Page() {
  return (
    <Suspense>
      <ConnectionsPage />
    </Suspense>
  );
}
