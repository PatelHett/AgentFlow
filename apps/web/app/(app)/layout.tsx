"use client";

import { usePathname, useRouter } from "next/navigation";
import { useEffect, useState, type ReactNode } from "react";

import { AppSidebar, type SidebarUser } from "@/components/app-sidebar";
import { getMe, logout } from "@/lib/apiClient";

export default function AppLayout({ children }: { children: ReactNode }) {
  const pathname = usePathname();
  const router = useRouter();
  const [user, setUser] = useState<SidebarUser | null>(null);

  useEffect(() => {
    void getMe()
      .then((me) => {
        const membership = me.memberships[0];
        if (!membership) return;
        setUser({
          name: me.display_name,
          email: me.email,
          role: membership.role,
          organizationName: membership.organization_name,
          organizationId: membership.organization_id,
        });
      })
      .catch(() => undefined);
  }, []);

  return (
    <div className="app-theme flex min-h-screen flex-col bg-background text-foreground md:flex-row">
      <AppSidebar
        pathname={pathname}
        user={user}
        onSignOut={() => {
          void logout().then(() => {
            router.replace("/login");
          });
        }}
      />
      <div className="min-w-0 flex-1">{children}</div>
    </div>
  );
}
