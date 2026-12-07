import type { ReactNode } from "react";

import { THEME_INIT_SCRIPT } from "@/lib/theme";

import "./globals.css";

export const metadata = { title: "AgentFlow", description: "AI-powered workflow automation" };

export default function RootLayout({ children }: { children: ReactNode }) {
  return (
    // The inline script sets the `dark` class before paint, so <html> differs from the server
    // render by design.
    <html lang="en" suppressHydrationWarning>
      <head>
        <script dangerouslySetInnerHTML={{ __html: THEME_INIT_SCRIPT }} />
      </head>
      <body>{children}</body>
    </html>
  );
}
