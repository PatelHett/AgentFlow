import { ExecutionList } from "@/features/executions/ExecutionList";

export const metadata = { title: "Executions | AgentFlow" };

export default async function ExecutionsPage({
  params,
}: {
  params: Promise<{ organizationId: string }>;
}) {
  const { organizationId } = await params;
  return <ExecutionList organizationId={organizationId} />;
}
