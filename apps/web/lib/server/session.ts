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

/** Rejects cross-site writes: an Origin header, when present, must be this site. */
export function sameOrigin(request: Request): boolean {
  const origin = request.headers.get("origin");
  if (origin === null) return true;
  try {
    return new URL(origin).host === request.headers.get("host");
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
