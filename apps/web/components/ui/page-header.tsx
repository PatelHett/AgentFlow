import { ChevronLeft } from "lucide-react";
import Link from "next/link";
import type { ReactNode } from "react";

import { cn } from "@/lib/utils";

export interface PageHeaderProps {
  title: ReactNode;
  description?: ReactNode;
  /** Buttons or links on the right; the primary action goes last. */
  actions?: ReactNode;
  /** A link to the parent page, shown above the title. */
  back?: { href: string; label: string };
  /** Extra content under the title, such as a status line. */
  children?: ReactNode;
  className?: string;
}

/** The top of every page: title (the page's only h1), plain-language description and actions. */
export function PageHeader({
  title,
  description,
  actions,
  back,
  children,
  className,
}: PageHeaderProps) {
  return (
    <header className={cn("space-y-2", className)}>
      {back && (
        <Link
          href={back.href}
          className="-ml-1 inline-flex items-center gap-0.5 rounded-md px-1 text-sm text-muted-foreground transition-colors hover:text-foreground"
        >
          <ChevronLeft aria-hidden="true" className="size-4" />
          {back.label}
        </Link>
      )}
      <div className="flex flex-col gap-4 sm:flex-row sm:items-start sm:justify-between">
        <div className="min-w-0 space-y-1">
          <h1 className="break-words text-2xl font-semibold tracking-tight">{title}</h1>
          {description && <p className="max-w-2xl text-sm text-muted-foreground">{description}</p>}
          {children}
        </div>
        {actions && <div className="flex shrink-0 flex-wrap items-center gap-2">{actions}</div>}
      </div>
    </header>
  );
}
