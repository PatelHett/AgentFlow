import { ExecutionScreen } from "@/features/executions/ExecutionScreen";

export const metadata = { title: "Execution | AgentFlow" };

export default async function ExecutionPage({
  params,
}: {
  params: Promise<{ organizationId: string; executionId: string }>;
}) {
  const { organizationId, executionId } = await params;
  return <ExecutionScreen organizationId={organizationId} executionId={executionId} />;
}
