import Link from "next/link";

import { HealthStatus } from "@/features/health/HealthStatus";
import { fetchHealth } from "@/lib/api";

export const dynamic = "force-dynamic";
export const metadata = { title: "Status | AgentFlow" };

/** Service status: the web app reaching the API over the Compose network (checked by the stack tests). */
export default async function StatusPage() {
  const health = await fetchHealth();
  return (
    <main className="mx-auto max-w-xl space-y-4 p-8">
      <h1 className="text-2xl font-semibold tracking-tight">AgentFlow status</h1>
      <div className="rounded-lg border bg-card p-4 shadow-sm">
        <HealthStatus health={health} />
      </div>
      <Link href="/workflows" className="text-sm underline">
        Open workflows
      </Link>
    </main>
  );
}
