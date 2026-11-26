import path from "node:path";

import type { NextConfig } from "next";

import { executionsContentSecurityPolicy, securityHeaders } from "./lib/securityHeaders";

const nextConfig: NextConfig = {
  transpilePackages: ["@agentflow/shared-types", "@agentflow/workflow-schema"],
  output: "standalone",
  // Monorepo: trace dependencies from the repo root so workspace packages are bundled.
  outputFileTracingRoot: path.join(import.meta.dirname, "../.."),
  poweredByHeader: false,
  headers() {
    const development = process.env.NODE_ENV !== "production";
    const behindTls = process.env["HSTS_ENABLED"] === "true";
    return Promise.resolve([
      { source: "/:path*", headers: securityHeaders(development, behindTls) },
      {
        source: "/executions/:path*",
        headers: [
          {
            key: "Content-Security-Policy",
            value: executionsContentSecurityPolicy(development),
          },
        ],
      },
    ]);
  },
};

export default nextConfig;
