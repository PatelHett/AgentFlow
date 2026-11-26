/**
 * Security headers for every response of the web app (ADR-018).
 *
 * The CSP keeps 'unsafe-inline' for scripts and styles because Next.js emits inline bootstrap
 * scripts and Tailwind/React Flow set inline styles; replacing it with per-request nonces needs
 * dynamic rendering of every page (see docs/architecture/production-readiness.md, limitations).
 * Everything else is locked to this origin: the browser only ever talks to the BFF routes.
 */
export interface Header {
  key: string;
  value: string;
}

export function contentSecurityPolicy(development: boolean): string {
  const script = ["'self'", "'unsafe-inline'", ...(development ? ["'unsafe-eval'"] : [])];
  return [
    "default-src 'self'",
    `script-src ${script.join(" ")}`,
    "style-src 'self' 'unsafe-inline'",
    "img-src 'self' data: blob:",
    "font-src 'self' data:",
    "connect-src 'self'",
    "object-src 'none'",
    "base-uri 'self'",
    "form-action 'self'",
    "frame-ancestors 'none'",
  ].join("; ");
}

/**
 * The Execution routes render untrusted content (ADR-032), so they get a stricter policy on top
 * of the global one (both are enforced, the intersection applies): nothing but this origin's
 * scripts, styles, fonts and fetches; no images, frames, media, workers or manifests at all.
 */
export function executionsContentSecurityPolicy(development: boolean): string {
  const script = ["'self'", "'unsafe-inline'", ...(development ? ["'unsafe-eval'"] : [])];
  return [
    "default-src 'none'",
    `script-src ${script.join(" ")}`,
    "style-src 'self' 'unsafe-inline'",
    "font-src 'self'",
    "connect-src 'self'",
    "img-src 'none'",
    "frame-src 'none'",
    "media-src 'none'",
    "worker-src 'none'",
    "manifest-src 'none'",
    "object-src 'none'",
    "base-uri 'none'",
    "form-action 'self'",
    "frame-ancestors 'none'",
  ].join("; ");
}

export function securityHeaders(development: boolean, behindTls = false): Header[] {
  const headers: Header[] = [
    { key: "Content-Security-Policy", value: contentSecurityPolicy(development) },
    { key: "X-Content-Type-Options", value: "nosniff" },
    { key: "X-Frame-Options", value: "DENY" },
    { key: "Referrer-Policy", value: "strict-origin-when-cross-origin" },
    {
      key: "Permissions-Policy",
      value: "camera=(), microphone=(), geolocation=(), payment=(), usb=()",
    },
    { key: "Cross-Origin-Opener-Policy", value: "same-origin" },
  ];
  if (behindTls) {
    headers.push({
      key: "Strict-Transport-Security",
      value: "max-age=63072000; includeSubDomains",
    });
  }
  return headers;
}
