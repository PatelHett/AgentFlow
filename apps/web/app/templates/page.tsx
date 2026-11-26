"use client";

import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";

import { templatesApi } from "@/features/bundles/api";
import { TemplateGallery } from "@/features/templates/TemplateGallery";
import { ApiError, getMe } from "@/lib/apiClient";

export default function TemplatesPage() {
  const router = useRouter();
  const [membership, setMembership] = useState<{ id: string; role: string } | null>(null);
  const [error, setError] = useState("");

  useEffect(() => {
    void (async () => {
      try {
        const me = await getMe();
        const first = me.memberships[0];
        if (first) setMembership({ id: first.organization_id, role: first.role });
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
  if (!membership) return <p className="p-6 text-sm">Loading...</p>;
  return (
    <TemplateGallery organizationId={membership.id} role={membership.role} api={templatesApi} />
  );
}
