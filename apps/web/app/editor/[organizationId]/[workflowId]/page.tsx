import { EditorRoute } from "@/features/editor/EditorRoute";

export const metadata = { title: "Workflow editor | AgentFlow" };

export default async function EditorPage({
  params,
  searchParams,
}: {
  params: Promise<{ organizationId: string; workflowId: string }>;
  searchParams: Promise<{ assistant?: string | string[] }>;
}) {
  const { organizationId, workflowId } = await params;
  const { assistant } = await searchParams;
  return (
    <EditorRoute
      organizationId={organizationId}
      workflowId={workflowId}
      openAssistant={assistant === "open"}
    />
  );
}
