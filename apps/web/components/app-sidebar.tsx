"use client";

import {
  Activity,
  Bot,
  Brain,
  Inbox,
  KeyRound,
  LayoutDashboard,
  LayoutTemplate,
  LogOut,
  Mail,
  Menu,
  Sparkles,
  Upload,
  Users,
  Workflow,
  X,
  type LucideIcon,
} from "lucide-react";
import Link from "next/link";
import { useState, type ReactNode } from "react";

import { ThemeSwitch } from "@/components/theme-switch";
import { Wordmark } from "@/components/wordmark";
import { PendingApprovalsBadge } from "@/features/approvals/PendingApprovalsBadge";
import { cn } from "@/lib/utils";

export interface SidebarUser {
  name: string;
  email: string;
  role: string;
  organizationName: string;
  organizationId: string;
}

interface NavItem {
  href: string;
  label: string;
  icon: LucideIcon;
  /** Shown after the label, such as a count. */
  badge?: ReactNode;
}

const ROLE_LABELS: Record<string, string> = {
  owner: "Owner",
  admin: "Admin",
  editor: "Editor",
  viewer: "Viewer",
};

export const roleLabel = (role: string): string =>
  ROLE_LABELS[role] ?? role.charAt(0).toUpperCase() + role.slice(1);

function navGroups(
  organizationId: string | null,
  role: string | null,
): { title: string; items: NavItem[] }[] {
  return [
    {
      title: "Build",
      items: [
        { href: "/workflows", label: "Workflows", icon: Workflow },
        { href: "/agents", label: "Agents", icon: Bot },
        { href: "/templates", label: "Templates", icon: LayoutTemplate },
        { href: "/import", label: "Import", icon: Upload },
      ],
    },
    {
      title: "Monitor",
      items: [
        { href: "/dashboard", label: "Dashboard", icon: LayoutDashboard },
        ...(organizationId
          ? [
              { href: `/executions/${organizationId}`, label: "Executions", icon: Activity },
              // viewers cannot see approvals, so they get neither the page nor the count
              ...(role && role !== "viewer"
                ? [
                    {
                      href: "/approvals",
                      label: "Approvals",
                      icon: Inbox,
                      badge: <PendingApprovalsBadge organizationId={organizationId} />,
                    },
                  ]
                : []),
            ]
          : []),
      ],
    },
    {
      title: "Settings",
      items: [
        { href: "/settings/llm-providers", label: "LLM providers", icon: Sparkles },
        { href: "/settings/connections", label: "Gmail connections", icon: Mail },
        { href: "/settings/google-app", label: "Google app", icon: KeyRound },
        { href: "/settings/memory", label: "Memory", icon: Brain },
        { href: "/settings/members", label: "Members", icon: Users },
      ],
    },
  ];
}

function initials(name: string): string {
  const parts = name.trim().split(/\s+/).filter(Boolean);
  const letters = parts.length > 1 ? `${parts[0]?.[0] ?? ""}${parts[1]?.[0] ?? ""}` : name[0];
  return (letters ?? "?").toUpperCase();
}

export interface AppSidebarProps {
  pathname: string;
  /** The signed-in user, or null while it loads. */
  user: SidebarUser | null;
  onSignOut: () => void;
}

/** The app's navigation: one sidebar on wide screens, a collapsible menu on narrow ones. */
export function AppSidebar({ pathname, user, onSignOut }: AppSidebarProps) {
  const [open, setOpen] = useState(false);
  const isActive = (href: string) => pathname === href || pathname.startsWith(`${href}/`);
  const groups = navGroups(user?.organizationId ?? null, user?.role ?? null).filter(
    (g) => g.items.length > 0,
  );

  return (
    <aside className="sticky top-0 z-30 flex shrink-0 flex-col border-b bg-muted/40 backdrop-blur md:h-screen md:w-64 md:border-b-0 md:border-r">
      <div className="flex h-14 items-center justify-between px-4 md:h-16 md:px-5">
        <Link href="/workflows" aria-label="AgentFlow home" className="rounded-md">
          <Wordmark />
        </Link>
        <button
          type="button"
          aria-expanded={open}
          aria-controls="app-nav-panel"
          aria-label={open ? "Close menu" : "Open menu"}
          onClick={() => {
            setOpen((value) => !value);
          }}
          className="inline-flex size-9 items-center justify-center rounded-md text-muted-foreground hover:bg-accent hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring md:hidden"
        >
          {open ? (
            <X aria-hidden="true" className="size-5" />
          ) : (
            <Menu aria-hidden="true" className="size-5" />
          )}
        </button>
      </div>

      <div
        id="app-nav-panel"
        className={cn(
          "min-h-0 flex-1 flex-col border-t md:flex md:border-t-0",
          open ? "flex max-h-[calc(100vh-3.5rem)]" : "hidden",
        )}
      >
        <nav aria-label="Main" className="flex-1 space-y-6 overflow-y-auto px-3 py-4 md:pt-2">
          {groups.map((group) => (
            <div key={group.title} className="space-y-1">
              <p className="px-3 pb-1 text-[11px] font-semibold uppercase tracking-wider text-muted-foreground/80">
                {group.title}
              </p>
              {group.items.map((item) => {
                const active = isActive(item.href);
                const Icon = item.icon;
                return (
                  <Link
                    key={item.href}
                    href={item.href}
                    aria-current={active ? "page" : undefined}
                    onClick={() => {
                      setOpen(false);
                    }}
                    className={cn(
                      "group flex items-center gap-2.5 rounded-md px-3 py-2 text-sm transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring",
                      active
                        ? "bg-background font-medium text-foreground shadow-sm ring-1 ring-border"
                        : "text-muted-foreground hover:bg-accent hover:text-foreground",
                    )}
                  >
                    <Icon
                      aria-hidden="true"
                      className={cn(
                        "size-4 shrink-0",
                        active ? "text-indigo-600 dark:text-indigo-400" : "opacity-80",
                      )}
                    />
                    {item.label}
                    {item.badge}
                  </Link>
                );
              })}
            </div>
          ))}
        </nav>

        <div className="border-t p-3">
          <ThemeSwitch className="mb-2" />
          {user && (
            <div className="mb-2 flex items-center gap-3 rounded-md px-2 py-1.5">
              <span
                aria-hidden="true"
                className="flex size-8 shrink-0 items-center justify-center rounded-full bg-indigo-500/15 text-xs font-semibold text-indigo-700 dark:text-indigo-300"
              >
                {initials(user.name || user.email)}
              </span>
              <div className="min-w-0 flex-1 text-sm leading-tight">
                <p className="truncate font-medium" title={user.email}>
                  {user.name || user.email}
                </p>
                <p className="flex min-w-0 items-center gap-1 text-xs text-muted-foreground">
                  <span className="truncate">{user.organizationName}</span>
                  <span aria-hidden="true">·</span>
                  <span className="shrink-0">{roleLabel(user.role)}</span>
                </p>
              </div>
            </div>
          )}
          <button
            type="button"
            onClick={onSignOut}
            className="flex w-full items-center gap-2.5 rounded-md px-3 py-2 text-sm text-muted-foreground transition-colors hover:bg-accent hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
          >
            <LogOut aria-hidden="true" className="size-4" />
            Sign out
          </button>
        </div>
      </div>
    </aside>
  );
}
