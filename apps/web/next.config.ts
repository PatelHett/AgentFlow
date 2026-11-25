import type { NextConfig } from "next";

const nextConfig: NextConfig = {
  transpilePackages: ["@agentflow/shared-types", "@agentflow/workflow-schema"],
  output: "standalone",
};

export default nextConfig;
