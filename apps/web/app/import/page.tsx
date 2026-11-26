"use client";

import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";

import { bundlesApi } from "@/features/bundles/api";
import { ImportScreen } from "@/features/bundles/ImportScreen";
import { ApiError, getMe } from "@/lib/apiClient";

export default function ImportPage() {
  const router = useRouter();
  const [organizationId, setOrganizationId] = useState<string | null>(null);
  const [error, setError] = useState("");

  useEffect(() => {
    void (async () => {
      try {
        const me = await getMe();
        const membership = me.memberships[0];
        if (membership) setOrganizationId(membership.organization_id);
        else setError("You are not a member of any organization.");
      } catch (caught) {
        if (caught instanceof ApiError && caught.status === 401) router.replace("/login");
        else setError("The page could not be loaded.");
      }
    })();
  }, [router]);

  if (error)
    return (
      <p role="alert" className="p-6 text-sm text-destructive">
        {error}
      </p>
    );
  if (!organizationId) return <p className="p-6 text-sm">Loading...</p>;
  return <ImportScreen organizationId={organizationId} api={bundlesApi} />;
}
