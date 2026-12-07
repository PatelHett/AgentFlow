import { DashboardPage } from "@/features/insights/DashboardPage";

export const metadata = { title: "Dashboard | AgentFlow" };

export default async function Dashboard({
  searchParams,
}: {
  searchParams: Promise<Record<string, string | string[] | undefined>>;
}) {
  const query = new URLSearchParams();
  for (const [key, value] of Object.entries(await searchParams)) {
    if (typeof value === "string") query.set(key, value);
  }
  // The dashboard starts from the URL's period, workflow and tab and writes changes back.
  return <DashboardPage initialQuery={query.toString()} />;
}
