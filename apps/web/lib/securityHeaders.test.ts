// @vitest-environment node
import { describe, expect, it } from "vitest";

import {
  contentSecurityPolicy,
  executionsContentSecurityPolicy,
  securityHeaders,
} from "./securityHeaders";

describe("security headers", () => {
  const headers = Object.fromEntries(securityHeaders(false).map((h) => [h.key, h.value]));

  it("sets the baseline protections", () => {
    expect(headers["X-Content-Type-Options"]).toBe("nosniff");
    expect(headers["X-Frame-Options"]).toBe("DENY");
    expect(headers["Referrer-Policy"]).toBe("strict-origin-when-cross-origin");
    expect(headers["Permissions-Policy"]).toContain("camera=()");
    expect(headers["Cross-Origin-Opener-Policy"]).toBe("same-origin");
  });

  it("has a CSP that forbids framing, plugins, foreign origins and base tag injection", () => {
    const csp = headers["Content-Security-Policy"] ?? "";
    for (const directive of [
      "default-src 'self'",
      "frame-ancestors 'none'",
      "object-src 'none'",
      "base-uri 'self'",
      "form-action 'self'",
      "connect-src 'self'",
    ]) {
      expect(csp).toContain(directive);
    }
    expect(csp).not.toContain("*");
    expect(csp).not.toContain("unsafe-eval");
  });

  it("allows unsafe-eval only for the development server", () => {
    expect(contentSecurityPolicy(true)).toContain("'unsafe-eval'");
    expect(contentSecurityPolicy(false)).not.toContain("'unsafe-eval'");
  });

  it("serves the Execution routes under a stricter CSP: no images, frames, media or workers", async () => {
    const csp = executionsContentSecurityPolicy(false);
    for (const directive of [
      "default-src 'none'",
      "img-src 'none'",
      "frame-src 'none'",
      "media-src 'none'",
      "worker-src 'none'",
      "connect-src 'self'",
      "frame-ancestors 'none'",
    ]) {
      expect(csp).toContain(directive);
    }
    expect(csp).not.toContain("data:");
    const config = (await import("../next.config")).default;
    const rules = (await config.headers?.()) ?? [];
    const rule = rules.find((r) => r.source === "/executions/:path*");
    expect(rule?.headers.find((h) => h.key === "Content-Security-Policy")?.value).toBe(
      executionsContentSecurityPolicy(process.env.NODE_ENV !== "production"),
    );
  });

  it("adds HSTS only when the deployment is behind TLS", () => {
    expect(headers["Strict-Transport-Security"]).toBeUndefined();
    const withTls = Object.fromEntries(securityHeaders(false, true).map((h) => [h.key, h.value]));
    expect(withTls["Strict-Transport-Security"]).toBe("max-age=63072000; includeSubDomains");
  });
});
