import type { ComponentProps, ReactNode } from "react";

import { cn } from "@/lib/utils";

/**
 * A bordered surface. With an `aria-label` or `aria-labelledby` it is a named region (a
 * `<section>`); without one it is a plain `<div>`.
 */
export function Card({ className, ...props }: ComponentProps<"section">) {
  const named = props["aria-label"] !== undefined || props["aria-labelledby"] !== undefined;
  // A div takes the same props here; the cast only satisfies the ref element type.
  const Comp = (named ? "section" : "div") as "section";
  return <Comp className={cn("rounded-xl border bg-card shadow-sm", className)} {...props} />;
}

export function CardHeader({
  title,
  description,
  actions,
  id,
  className,
}: {
  title: ReactNode;
  description?: ReactNode;
  actions?: ReactNode;
  /** Id of the title, for `aria-labelledby` on the Card. */
  id?: string;
  className?: string;
}) {
  return (
    <div
      className={cn(
        "flex flex-col gap-3 border-b px-5 py-4 sm:flex-row sm:items-center sm:justify-between",
        className,
      )}
    >
      <div className="min-w-0 space-y-0.5">
        <h2 id={id} className="text-base font-semibold tracking-tight">
          {title}
        </h2>
        {description && <p className="text-sm text-muted-foreground">{description}</p>}
      </div>
      {actions && <div className="flex shrink-0 flex-wrap items-center gap-2">{actions}</div>}
    </div>
  );
}

export function CardContent({ className, ...props }: ComponentProps<"div">) {
  return <div className={cn("px-5 py-4", className)} {...props} />;
}

export function CardFooter({ className, ...props }: ComponentProps<"div">) {
  return (
    <div
      className={cn(
        "flex flex-wrap items-center gap-2 rounded-b-xl border-t bg-muted/40 px-5 py-3",
        className,
      )}
      {...props}
    />
  );
}
