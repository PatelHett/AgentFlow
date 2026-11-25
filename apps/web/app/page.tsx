import Link from "next/link";

import { HealthStatus } from "@/features/health/HealthStatus";
import { fetchHealth } from "@/lib/api";

export const dynamic = "force-dynamic";

export default async function HomePage() {
  const health = await fetchHealth();
  return (
    <main className="p-6">
      <h1 className="text-2xl font-semibold">AgentFlow</h1>
      <HealthStatus health={health} />
      <p className="mt-4">
        <Link href="/workflows" className="underline">
          Open workflows
        </Link>
      </p>
    </main>
  );
}
