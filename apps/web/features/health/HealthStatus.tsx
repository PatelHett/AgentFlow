import type { HealthResponse } from "@agentflow/shared-types";

interface HealthStatusProps {
  health: HealthResponse | null;
}

export function HealthStatus({ health }: HealthStatusProps) {
  if (!health) {
    return (
      <div className="space-y-1">
        <p role="status" className="flex items-center gap-2 font-medium">
          <span aria-hidden="true" className="size-2.5 rounded-full bg-red-500" />
          API unreachable
        </p>
        <p className="text-sm text-muted-foreground">
          The web app cannot reach the API. If you run AgentFlow yourself, check that the API
          service is up, then reload this page.
        </p>
      </div>
    );
  }
  return (
    <div className="space-y-1">
      <p role="status" className="flex items-center gap-2 font-medium">
        <span aria-hidden="true" className="relative flex size-2.5">
          <span className="absolute inline-flex size-full rounded-full bg-emerald-400 opacity-60 motion-safe:animate-ping" />
          <span className="relative inline-flex size-2.5 rounded-full bg-emerald-500" />
        </span>
        API operational
      </p>
      <p className="text-sm text-muted-foreground">{`${health.service} v${health.version}`}</p>
    </div>
  );
}
