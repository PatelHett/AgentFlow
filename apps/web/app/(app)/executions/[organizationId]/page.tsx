import { ExecutionList } from "@/features/executions/ExecutionList";

export const metadata = { title: "Executions | AgentFlow" };

export default async function ExecutionsPage({
  params,
  searchParams,
}: {
  params: Promise<{ organizationId: string }>;
  searchParams: Promise<Record<string, string | string[] | undefined>>;
}) {
  const { organizationId } = await params;
  const query = new URLSearchParams();
  for (const [key, value] of Object.entries(await searchParams)) {
    if (typeof value === "string") query.set(key, value);
  }
  // The list starts from the URL's filters and writes each change back with router.replace.
  return <ExecutionList organizationId={organizationId} initialQuery={query.toString()} />;
}
