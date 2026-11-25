import { EditorScreen } from "@/features/editor/EditorScreen";

export const metadata = { title: "Workflow editor | AgentFlow" };

export default async function EditorPage({
  params,
}: {
  params: Promise<{ organizationId: string; workflowId: string }>;
}) {
  const { organizationId, workflowId } = await params;
  return <EditorScreen organizationId={organizationId} workflowId={workflowId} />;
}
