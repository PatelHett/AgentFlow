import path from "node:path";

import type { NextConfig } from "next";

const nextConfig: NextConfig = {
  transpilePackages: ["@agentflow/shared-types", "@agentflow/workflow-schema"],
  output: "standalone",
  // Monorepo: trace dependencies from the repo root so workspace packages are bundled.
  outputFileTracingRoot: path.join(import.meta.dirname, "../.."),
};

export default nextConfig;
