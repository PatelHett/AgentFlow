"use client";

import { useSearchParams } from "next/navigation";
import { Suspense } from "react";

import { Wordmark } from "@/components/wordmark";
import { AcceptInvitation } from "@/features/members/AcceptInvitation";

function InvitePage() {
  const token = useSearchParams().get("token") ?? "";
  return (
    <div className="app-theme min-h-screen bg-background text-foreground">
      <div className="flex min-h-screen flex-col items-center justify-center bg-muted/40 px-4 py-10">
        <main className="w-full max-w-sm space-y-6">
          <div className="flex justify-center">
            <Wordmark />
          </div>
          <div className="space-y-5 rounded-xl border bg-card p-6 shadow-sm">
            <h1 className="text-center text-xl font-semibold tracking-tight">
              You have been invited
            </h1>
            <AcceptInvitation token={token} />
          </div>
        </main>
      </div>
    </div>
  );
}

export default function InviteRoute() {
  return (
    <Suspense>
      <InvitePage />
    </Suspense>
  );
}
