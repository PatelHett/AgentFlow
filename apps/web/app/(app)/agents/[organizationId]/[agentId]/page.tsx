import { AgentScreen } from "@/features/agents/AgentScreen";

export const metadata = { title: "Agent | AgentFlow" };

export default async function AgentPage({
  params,
}: {
  params: Promise<{ organizationId: string; agentId: string }>;
}) {
  const { organizationId, agentId } = await params;
  return <AgentScreen organizationId={organizationId} agentId={agentId} />;
}
