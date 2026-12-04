import type { ComponentProps } from "react";

import { cn } from "@/lib/utils";

export type Tone = "neutral" | "primary" | "success" | "warning" | "danger" | "info" | "violet";

const TONES: Record<Tone, string> = {
  neutral: "border-border bg-muted text-muted-foreground",
  primary: "border-transparent bg-primary text-primary-foreground",
  success:
    "border-emerald-600/30 bg-emerald-500/10 text-emerald-800 dark:border-emerald-400/30 dark:text-emerald-300",
  warning:
    "border-amber-600/30 bg-amber-500/10 text-amber-800 dark:border-amber-400/30 dark:text-amber-300",
  danger: "border-red-600/30 bg-red-500/10 text-red-800 dark:border-red-400/30 dark:text-red-300",
  info: "border-blue-600/30 bg-blue-500/10 text-blue-800 dark:border-blue-400/30 dark:text-blue-300",
  violet:
    "border-violet-600/30 bg-violet-500/10 text-violet-800 dark:border-violet-400/30 dark:text-violet-300",
};

const DOTS: Record<Tone, string> = {
  neutral: "bg-muted-foreground",
  primary: "bg-primary-foreground",
  success: "bg-emerald-500",
  warning: "bg-amber-500",
  danger: "bg-red-500",
  info: "bg-blue-500",
  violet: "bg-violet-500",
};

export interface BadgeProps extends ComponentProps<"span"> {
  tone?: Tone;
}

/** A small label. Its text says what it means; the colour only reinforces it. */
export function Badge({ tone = "neutral", className, ...props }: BadgeProps) {
  return (
    <span
      data-tone={tone}
      className={cn(
        "inline-flex items-center gap-1.5 whitespace-nowrap rounded-full border px-2 py-0.5 text-xs font-medium",
        TONES[tone],
        className,
      )}
      {...props}
    />
  );
}

/** A Badge with a status dot, for states such as Active, Failed or Draft. */
export function StatusPill({ tone = "neutral", children, ...props }: BadgeProps) {
  return (
    <Badge tone={tone} {...props}>
      <span aria-hidden="true" className={cn("size-1.5 rounded-full", DOTS[tone])} />
      {children}
    </Badge>
  );
}
