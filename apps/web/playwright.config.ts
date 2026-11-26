import path from "node:path";

import { defineConfig, devices } from "@playwright/test";

/**
 * End-to-end tests run against servers started from THIS checkout, never the Docker stack:
 * a throwaway-database API on :8100 and a Next dev server on :3100 that proxies to it.
 * Needs Postgres and AGENTFLOW_DATABASE_URL (see docs/architecture/editor.md).
 */
const API_PORT = 8100;
const WEB_PORT = 3100;
const FAKE_LLM_PORT = 8101; // a fake OpenAI-compatible provider (ADR-023); no network, no real key
const repoRoot = path.resolve(import.meta.dirname, "../..");

export default defineConfig({
  testDir: "./e2e",
  testMatch: "**/*.spec.ts",
  fullyParallel: false,
  workers: 1,
  reporter: [["list"]],
  timeout: 60_000,
  use: { baseURL: `http://localhost:${String(WEB_PORT)}`, trace: "retain-on-failure" },
  projects: [{ name: "chromium", use: { ...devices["Desktop Chrome"] } }],
  webServer: [
    {
      command: `uv run python apps/web/e2e/support/fake_llm_server.py ${String(FAKE_LLM_PORT)}`,
      cwd: repoRoot,
      url: `http://127.0.0.1:${String(FAKE_LLM_PORT)}/`,
      reuseExistingServer: false,
      timeout: 30_000,
    },
    {
      command: `uv run python apps/web/e2e/support/api_server.py ${String(API_PORT)}`,
      cwd: repoRoot,
      url: `http://127.0.0.1:${String(API_PORT)}/health`,
      reuseExistingServer: false,
      timeout: 90_000,
      gracefulShutdown: { signal: "SIGTERM", timeout: 15_000 },
    },
    {
      command: `pnpm exec next dev -p ${String(WEB_PORT)}`,
      cwd: import.meta.dirname,
      url: `http://localhost:${String(WEB_PORT)}/login`,
      reuseExistingServer: false,
      timeout: 120_000,
      env: {
        API_URL: `http://127.0.0.1:${String(API_PORT)}`,
        PUBLIC_ORIGIN: `http://localhost:${String(WEB_PORT)}`,
        NEXT_TELEMETRY_DISABLED: "1",
      },
    },
  ],
});
