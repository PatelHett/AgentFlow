import { ArrowRight } from "lucide-react";
import Link from "next/link";

import { Wordmark } from "@/components/wordmark";
import { Button } from "@/components/ui/button";
import { HealthStatus } from "@/features/health/HealthStatus";
import { fetchHealth } from "@/lib/api";

export const dynamic = "force-dynamic";
export const metadata = { title: "Status | AgentFlow" };

/** Service status: the web app reaching the API over the Compose network (checked by the stack tests). */
export default async function StatusPage() {
  const health = await fetchHealth();
  return (
    <div className="app-theme min-h-screen bg-background text-foreground">
      <div className="flex min-h-screen flex-col items-center justify-center bg-muted/40 px-4 py-10">
        <main className="w-full max-w-md space-y-6">
          <div className="flex justify-center">
            <Wordmark />
          </div>
          <div className="space-y-4 rounded-xl border bg-card p-6 shadow-sm">
            <h1 className="text-xl font-semibold tracking-tight">AgentFlow status</h1>
            <HealthStatus health={health} />
          </div>
          <div className="flex justify-center">
            <Button asChild variant="outline">
              <Link href="/workflows">
                Open workflows
                <ArrowRight aria-hidden="true" />
              </Link>
            </Button>
          </div>
        </main>
      </div>
    </div>
  );
}
