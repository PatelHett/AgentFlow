"use client";

import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { useEffect, useState, type ReactNode } from "react";

import { Button } from "@/components/ui/button";
import { getMe, logout } from "@/lib/apiClient";

interface NavItem {
  href: string;
  label: string;
}

const GROUPS: { title: string; items: NavItem[] }[] = [
  {
    title: "Build",
    items: [
      { href: "/workflows", label: "Workflows" },
      { href: "/agents", label: "Agents" },
      { href: "/templates", label: "Templates" },
      { href: "/import", label: "Import" },
    ],
  },
  {
    title: "Settings",
    items: [
      { href: "/settings/llm-providers", label: "LLM providers" },
      { href: "/settings/connections", label: "Gmail connections" },
      { href: "/settings/google-app", label: "Google app" },
      { href: "/settings/memory", label: "Memory" },
    ],
  },
];

export default function AppLayout({ children }: { children: ReactNode }) {
  const pathname = usePathname();
  const router = useRouter();
  const [organizationId, setOrganizationId] = useState<string | null>(null);

  useEffect(() => {
    void getMe()
      .then((me) => {
        setOrganizationId(me.memberships[0]?.organization_id ?? null);
      })
      .catch(() => undefined);
  }, []);

  const groups = organizationId
    ? [
        GROUPS[0] as (typeof GROUPS)[number],
        {
          title: "Monitor",
          items: [{ href: `/executions/${organizationId}`, label: "Execution history" }],
        },
        GROUPS[1] as (typeof GROUPS)[number],
      ]
    : GROUPS;

  const isActive = (href: string) => pathname === href || pathname.startsWith(`${href}/`);

  return (
    <div className="flex min-h-screen flex-col md:flex-row">
      <aside className="flex shrink-0 flex-col border-b bg-muted/40 md:sticky md:top-0 md:h-screen md:w-60 md:border-b-0 md:border-r">
        <Link href="/workflows" className="px-5 py-4 text-lg font-semibold tracking-tight">
          AgentFlow
        </Link>
        <nav aria-label="Main" className="flex-1 space-y-5 overflow-y-auto px-3 pb-4">
          {groups.map((group) => (
            <div key={group.title} className="space-y-1">
              <p className="px-2 text-xs font-medium uppercase tracking-wide text-muted-foreground">
                {group.title}
              </p>
              {group.items.map((item) => (
                <Link
                  key={item.href}
                  href={item.href}
                  aria-current={isActive(item.href) ? "page" : undefined}
                  className={`block rounded-md px-2 py-1.5 text-sm transition-colors hover:bg-accent ${
                    isActive(item.href)
                      ? "bg-accent font-medium text-accent-foreground"
                      : "text-muted-foreground"
                  }`}
                >
                  {item.label}
                </Link>
              ))}
            </div>
          ))}
        </nav>
        <div className="border-t p-3">
          <Button
            variant="outline"
            size="sm"
            className="w-full"
            onClick={() => {
              void logout().then(() => {
                router.replace("/login");
              });
            }}
          >
            Sign out
          </Button>
        </div>
      </aside>
      <div className="min-w-0 flex-1">{children}</div>
    </div>
  );
}
