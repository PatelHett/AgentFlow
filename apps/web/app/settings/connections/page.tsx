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
    <main className="mx-auto max-w-2xl space-y-6 p-6">
      <div className="flex items-center justify-between">
        <h1 className="text-2xl font-semibold">Gmail connections</h1>
        <nav className="flex gap-4 text-sm">
          {isAdmin && (
            <Link href="/settings/google-app" className="underline">
              Settings: Google app
            </Link>
          )}
          <Link href="/workflows" className="underline">
            Back to workflows
          </Link>
        </nav>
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
