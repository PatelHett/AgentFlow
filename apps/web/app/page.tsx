import { HealthStatus } from "@/features/health/HealthStatus";
import { fetchHealth } from "@/lib/api";

export const dynamic = "force-dynamic";

export default async function HomePage() {
  const health = await fetchHealth();
  return (
    <main>
      <h1>AgentFlow</h1>
      <HealthStatus health={health} />
    </main>
  );
}
