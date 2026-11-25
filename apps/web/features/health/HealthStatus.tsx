import type { HealthResponse } from "@agentflow/shared-types";

interface HealthStatusProps {
  health: HealthResponse | null;
}

export function HealthStatus({ health }: HealthStatusProps) {
  if (!health) {
    return <p role="status">API unreachable</p>;
  }
  return (
    <div>
      <p role="status">API operational</p>
      <p>{`${health.service} v${health.version}`}</p>
    </div>
  );
}
