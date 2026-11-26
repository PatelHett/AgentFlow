"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";

import { ApiError, getMe, type Membership } from "@/lib/apiClient";
import { MemoryScreen } from "@/features/memory/MemoryScreen";

export default function MemoryPage() {
  const router = useRouter();
  const [session, setSession] = useState<{ membership: Membership; userId: string } | null>(null);
  const [error, setError] = useState("");

  useEffect(() => {
    void (async () => {
      try {
        const me = await getMe();
        const first = me.memberships[0];
        if (first) setSession({ membership: first, userId: me.user_id });
        else setError("You are not a member of any organization.");
      } catch (caught) {
        if (caught instanceof ApiError && caught.status === 401) router.replace("/login");
        else setError("Settings could not be loaded.");
      }
    })();
  }, [router]);

  return (
    <main className="mx-auto max-w-2xl space-y-6 p-6">
      <div className="flex items-center justify-between">
        <h1 className="text-2xl font-semibold">Memory</h1>
        <Link href="/workflows" className="text-sm underline">
          Back to workflows
        </Link>
      </div>
      {error && (
        <p role="alert" className="text-sm text-destructive">
          {error}
        </p>
      )}
      {session && (
        <MemoryScreen
          organizationId={session.membership.organization_id}
          role={session.membership.role}
          userId={session.userId}
        />
      )}
    </main>
  );
}
