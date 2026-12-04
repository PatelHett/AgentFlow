import type { ComponentProps } from "react";

import { cn } from "@/lib/utils";

const WIDTHS = {
  narrow: "max-w-3xl",
  default: "max-w-5xl",
  wide: "max-w-6xl",
} as const;

/** The content column of a page: one landmark, one width scale and one gutter everywhere. */
export function Page({
  width = "default",
  className,
  ...props
}: ComponentProps<"main"> & { width?: keyof typeof WIDTHS | undefined }) {
  return (
    <main
      className={cn(
        "mx-auto w-full space-y-6 px-4 py-6 sm:px-6 lg:px-8 lg:py-8",
        WIDTHS[width],
        className,
      )}
      {...props}
    />
  );
}
