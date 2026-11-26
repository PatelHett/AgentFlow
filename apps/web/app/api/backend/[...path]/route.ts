import { NextResponse, type NextRequest } from "next/server";

import {
  apiUrl,
  bodyTooLarge,
  forwardedHeaders,
  clearTokens,
  isTokenPair,
  readTokens,
  sameOrigin,
  storeTokens,
  type TokenPair,
} from "@/lib/server/session";

/** The only upstream paths the browser may reach through this proxy (login/logout have routes). */
const ALLOWED = [/^organizations(\/|$)/, /^auth\/me$/];

interface Context {
  params: Promise<{ path: string[] }>;
}

async function forward(
  request: NextRequest,
  segments: string[],
  body: string | undefined,
  token: string | undefined,
): Promise<Response> {
  const headers: Record<string, string> = {
    accept: "application/json",
    ...forwardedHeaders(request),
  };
  if (token) headers["authorization"] = `Bearer ${token}`;
  if (body !== undefined) headers["content-type"] = "application/json";
  // ADR-020: optimistic concurrency on an Agent Draft is a precondition the API must see.
  const ifMatch = request.headers.get("if-match");
  if (ifMatch !== null) headers["if-match"] = ifMatch;
  // Each decoded segment is re-encoded: a `?`, `#` or `%` inside one must stay path data.
  const path = segments.map(encodeURIComponent).join("/");
  return fetch(`${apiUrl()}/${path}${request.nextUrl.search}`, {
    method: request.method,
    headers,
    ...(body === undefined ? {} : { body }),
    cache: "no-store",
  });
}

async function requestRefresh(refreshToken: string): Promise<TokenPair | null> {
  // A network failure throws (the caller answers 502 and keeps the session); a refusal is null.
  const response = await fetch(`${apiUrl()}/auth/refresh`, {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify({ refresh_token: refreshToken }),
    cache: "no-store",
  });
  if (!response.ok) return null;
  const tokens: unknown = await response.json().catch(() => null);
  return isTokenPair(tokens) ? tokens : null;
}

/** How long a rotated-out refresh token still maps to its successor (late parallel requests). */
const ROTATION_GRACE_MS = 30_000;
const refreshes = new Map<string, Promise<TokenPair | null>>();

/**
 * Single-flight refresh. Refresh tokens rotate, so parallel requests that all saw a 401 with the
 * same refresh token must share one call: a second use of a rotated token would be refused (or
 * revoke the session). A successful result is remembered briefly for requests that read the old
 * cookie before the browser received the new one.
 */
function refresh(refreshToken: string): Promise<TokenPair | null> {
  const inFlight = refreshes.get(refreshToken);
  if (inFlight) return inFlight;
  const started = requestRefresh(refreshToken).then(
    (tokens) => {
      if (tokens) setTimeout(() => refreshes.delete(refreshToken), ROTATION_GRACE_MS).unref();
      else refreshes.delete(refreshToken);
      return tokens;
    },
    (error: unknown) => {
      refreshes.delete(refreshToken);
      throw error;
    },
  );
  refreshes.set(refreshToken, started);
  return started;
}

async function handle(request: NextRequest, { params }: Context): Promise<Response> {
  const segments = (await params).path;
  const path = segments.join("/");
  if (
    segments.some((s) => s === "." || s === ".." || s.includes("/") || s.includes("\\")) ||
    !ALLOWED.some((pattern) => pattern.test(path))
  ) {
    return NextResponse.json({ detail: "not found" }, { status: 404 });
  }
  if (request.method !== "GET" && !sameOrigin(request)) {
    return NextResponse.json({ detail: "forbidden" }, { status: 403 });
  }
  if (bodyTooLarge(request)) {
    return NextResponse.json({ detail: "request too large" }, { status: 413 });
  }
  const body = request.method === "GET" ? undefined : await request.text();
  const { access, refresh: refreshToken } = await readTokens();

  let upstream: Response;
  try {
    upstream = await forward(request, segments, body, access);
    // The 15-minute access token expired: rotate once with the refresh cookie and retry.
    if (upstream.status === 401 && refreshToken) {
      const tokens = await refresh(refreshToken);
      if (tokens) {
        await storeTokens(tokens);
        upstream = await forward(request, segments, body, tokens.access_token);
      } else {
        await clearTokens();
      }
    }
  } catch {
    return NextResponse.json({ detail: "The API is unreachable" }, { status: 502 });
  }
  const headers: Record<string, string> = {
    "content-type": upstream.headers.get("content-type") ?? "application/json",
  };
  const traceId = upstream.headers.get("x-trace-id");
  if (traceId !== null) headers["x-trace-id"] = traceId;
  const retryAfter = upstream.headers.get("retry-after");
  if (upstream.status === 429 && retryAfter !== null) headers["retry-after"] = retryAfter;
  return new Response(upstream.status === 204 ? null : await upstream.text(), {
    status: upstream.status,
    headers,
  });
}

export const GET = handle;
export const POST = handle;
export const PATCH = handle;
export const DELETE = handle;
