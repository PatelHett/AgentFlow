"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";

import { ApiError, getMe, type Membership } from "@/lib/apiClient";
import { GoogleAppScreen } from "@/features/connections/GoogleAppScreen";

export default function GoogleAppPage() {
  const router = useRouter();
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

  return (
    <main className="mx-auto max-w-3xl space-y-6 p-8">
      <div className="flex items-center justify-between">
        <h1 className="text-2xl font-semibold">Google app</h1>
        <nav className="flex gap-4 text-sm">
          <Link href="/settings/connections" className="underline">
            Gmail connections
          </Link>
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
        <GoogleAppScreen
          organizationId={membership.organization_id}
          role={membership.role}
          defaultOrigin={typeof window === "undefined" ? "" : window.location.origin}
        />
      )}
    </main>
  );
}
