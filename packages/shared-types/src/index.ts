/** Mirrors `app.schemas.health.HealthResponse` in apps/api. */
export interface HealthResponse {
  status: "ok";
  service: string;
  version: string;
}
