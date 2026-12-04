import { ChevronRight } from "lucide-react";
import Link from "next/link";
import { Fragment, type ReactNode } from "react";

import { Wordmark } from "@/components/wordmark";
import { cn } from "@/lib/utils";

export interface Crumb {
  label: string;
  /** Omit on the last crumb: it is the current page. */
  href?: string;
}

export interface AppHeaderProps {
  crumbs: Crumb[];
  /** Buttons on the right, such as Save or Run. */
  actions?: ReactNode;
  /** Content between the trail and the actions, such as a save-state indicator. */
  children?: ReactNode;
  className?: string;
}

/**
 * A slim top bar for full-screen pages that have no sidebar (the workflow editor, an execution):
 * the product mark links home, a breadcrumb trail says where you are, actions sit on the right.
 * Labels are rendered as plain text.
 */
export function AppHeader({ crumbs, actions, children, className }: AppHeaderProps) {
  return (
    <header
      className={cn(
        "flex h-14 shrink-0 items-center gap-3 border-b bg-background/95 px-3 backdrop-blur sm:px-4",
        className,
      )}
    >
      <Link
        href="/workflows"
        aria-label="AgentFlow home"
        className="shrink-0 rounded-lg focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
      >
        <Wordmark withName={false} />
      </Link>
      <nav aria-label="Breadcrumb" className="min-w-0 flex-1">
        <ol className="flex min-w-0 items-center gap-1 text-sm">
          {crumbs.map((crumb, index) => {
            const last = index === crumbs.length - 1;
            return (
              <Fragment key={`${String(index)}-${crumb.label}`}>
                {index > 0 && (
                  <li aria-hidden="true" className="shrink-0 text-muted-foreground/60">
                    <ChevronRight className="size-4" />
                  </li>
                )}
                <li className={cn("min-w-0", last ? "truncate" : "shrink-0")}>
                  {crumb.href && !last ? (
                    <Link
                      href={crumb.href}
                      className="rounded px-1 text-muted-foreground transition-colors hover:text-foreground"
                    >
                      {crumb.label}
                    </Link>
                  ) : (
                    <span
                      aria-current={last ? "page" : undefined}
                      className={cn("px-1", last ? "font-medium" : "text-muted-foreground")}
                    >
                      {crumb.label}
                    </span>
                  )}
                </li>
              </Fragment>
            );
          })}
        </ol>
      </nav>
      {children}
      {actions && <div className="flex shrink-0 items-center gap-2">{actions}</div>}
    </header>
  );
}
