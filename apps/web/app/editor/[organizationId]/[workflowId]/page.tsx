import { EditorRoute } from "@/features/editor/EditorRoute";

export const metadata = { title: "Workflow editor | AgentFlow" };

export default async function EditorPage({
  params,
}: {
  params: Promise<{ organizationId: string; workflowId: string }>;
}) {
  const { organizationId, workflowId } = await params;
  return <EditorRoute organizationId={organizationId} workflowId={workflowId} />;
}
