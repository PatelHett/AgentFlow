"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";

import { ApiError, getMe, type Membership } from "@/lib/apiClient";
import { LlmProvidersScreen } from "@/features/llm-providers/LlmProvidersScreen";

export default function LlmProvidersPage() {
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
    <main className="mx-auto max-w-2xl space-y-6 p-6">
      <div className="flex items-center justify-between">
        <h1 className="text-2xl font-semibold">LLM providers</h1>
        <Link href="/workflows" className="text-sm underline">
          Back to workflows
        </Link>
      </div>
      {error && (
        <p role="alert" className="text-sm text-destructive">
          {error}
        </p>
      )}
      {membership && (
        <LlmProvidersScreen organizationId={membership.organization_id} role={membership.role} />
      )}
    </main>
  );
}
