import { cookies } from "next/headers";

/**
 * Session handling for the browser-facing BFF (see docs/architecture/editor.md).
 * Tokens live only in httpOnly cookies scoped to /api: page JavaScript, URLs, localStorage and
 * logs never see them. The Next.js route handlers attach them to upstream API calls.
 */
export const ACCESS_COOKIE = "af_access";
export const REFRESH_COOKIE = "af_refresh";
const SESSION_SECONDS = 30 * 24 * 3600;

export function apiUrl(): string {
  return process.env["API_URL"] ?? "http://localhost:8000";
}

export interface TokenPair {
  access_token: string;
  refresh_token: string;
  expires_in: number;
}

function cookieOptions(maxAge: number) {
  return {
    httpOnly: true,
    sameSite: "strict" as const,
    secure:
      (process.env["COOKIE_SECURE"] ?? String(process.env.NODE_ENV === "production")) === "true",
    path: "/api",
    maxAge,
  };
}

export async function storeTokens(tokens: TokenPair): Promise<void> {
  const jar = await cookies();
  jar.set(ACCESS_COOKIE, tokens.access_token, cookieOptions(tokens.expires_in));
  jar.set(REFRESH_COOKIE, tokens.refresh_token, cookieOptions(SESSION_SECONDS));
}

export async function clearTokens(): Promise<void> {
  const jar = await cookies();
  jar.set(ACCESS_COOKIE, "", { ...cookieOptions(0), maxAge: 0 });
  jar.set(REFRESH_COOKIE, "", { ...cookieOptions(0), maxAge: 0 });
}

export async function readTokens(): Promise<{
  access: string | undefined;
  refresh: string | undefined;
}> {
  const jar = await cookies();
  return { access: jar.get(ACCESS_COOKIE)?.value, refresh: jar.get(REFRESH_COOKIE)?.value };
}

/**
 * Rejects cross-site writes. A state-changing request must prove where it came from: browsers
 * always send `Sec-Fetch-Site` (and `Origin` on POST/PATCH/DELETE) and page JavaScript cannot
 * forge either. A request with neither is not a browser navigation of ours and is refused.
 * The Origin is compared with the configured `PUBLIC_ORIGIN` (the site users type, e.g.
 * https://app.example.com); only when that is unset (local development) does it fall back to the
 * Host header, which a proxy or client can influence, so production must set it.
 */
export function sameOrigin(request: Request): boolean {
  const origin = request.headers.get("origin") || null;
  const fetchSite = request.headers.get("sec-fetch-site");
  if (origin === null && fetchSite === null) return false;
  if (fetchSite !== null && fetchSite !== "same-origin") return false;
  if (origin === null) return true;
  try {
    const parsed = new URL(origin);
    const configured = process.env["PUBLIC_ORIGIN"];
    if (configured) return parsed.origin === new URL(configured).origin;
    return parsed.host === request.headers.get("host");
  } catch {
    return false;
  }
}

export function isTokenPair(value: unknown): value is TokenPair {
  if (typeof value !== "object" || value === null) return false;
  const v = value as Record<string, unknown>;
  return (
    typeof v["access_token"] === "string" &&
    typeof v["refresh_token"] === "string" &&
    typeof v["expires_in"] === "number"
  );
}

export const MAX_BODY_BYTES = 1024 * 1024;

/** True when the declared body size exceeds the cap (checked before the body is read). */
export function bodyTooLarge(request: Request): boolean {
  const declared = Number(request.headers.get("content-length") ?? "0");
  return Number.isFinite(declared) && declared > MAX_BODY_BYTES;
}

/**
 * The address the reverse proxy saw: only the LAST X-Forwarded-For hop, which our own proxy
 * appended; earlier entries are client-supplied. Forwarded so the API can rate limit per client.
 */
export function clientAddress(request: Request): string | undefined {
  const forwarded = request.headers.get("x-forwarded-for");
  const last = forwarded?.split(",").pop()?.trim();
  return last ? last : undefined;
}

export function forwardedHeaders(request: Request): Record<string, string> {
  const address = clientAddress(request);
  return address === undefined ? {} : { "x-forwarded-for": address };
}
