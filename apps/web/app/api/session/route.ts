import { NextResponse } from "next/server";

import {
  apiUrl,
  bodyTooLarge,
  clearTokens,
  forwardedHeaders,
  isTokenPair,
  readTokens,
  sameOrigin,
  storeTokens,
} from "@/lib/server/session";

const EMAIL = /^[^\s:@]+@[^\s:@]+\.[^\s:@]+$/;

/**
 * Log in. With a password the credential is `local:<email>:<password>` (the production provider,
 * operator-provisioned users); without one it is the development provider's `dev:<email>`, which
 * the API refuses in production.
 */
export async function POST(request: Request): Promise<NextResponse> {
  if (!sameOrigin(request)) return NextResponse.json({ detail: "forbidden" }, { status: 403 });
  if (bodyTooLarge(request)) {
    return NextResponse.json({ detail: "request too large" }, { status: 413 });
  }
  const body = (await request.json().catch(() => null)) as {
    email?: unknown;
    password?: unknown;
  } | null;
  const email = typeof body?.email === "string" ? body.email.trim() : "";
  const password = typeof body?.password === "string" ? body.password : "";
  if (!EMAIL.test(email) || email.length > 254) {
    return NextResponse.json({ detail: "Enter a valid email address" }, { status: 400 });
  }
  const upstream = await fetch(`${apiUrl()}/auth/login`, {
    method: "POST",
    headers: { "content-type": "application/json", ...forwardedHeaders(request) },
    body: JSON.stringify({
      credential: password ? `local:${email}:${password}` : `dev:${email}`,
    }),
    cache: "no-store",
  }).catch(() => null);
  if (upstream === null) {
    return NextResponse.json({ detail: "The API is unreachable" }, { status: 502 });
  }
  if (upstream.status === 429) {
    // Throttled: say so (and when to retry) instead of a misleading "login failed".
    return NextResponse.json(
      { detail: "rate limit exceeded" },
      { status: 429, headers: { "retry-after": upstream.headers.get("retry-after") ?? "60" } },
    );
  }
  const tokens: unknown = await upstream.json().catch(() => null);
  if (!upstream.ok || !isTokenPair(tokens)) {
    return NextResponse.json({ detail: "Login failed" }, { status: 401 });
  }
  await storeTokens(tokens);
  return NextResponse.json({ ok: true });
}

export async function DELETE(request: Request): Promise<NextResponse> {
  if (!sameOrigin(request)) return NextResponse.json({ detail: "forbidden" }, { status: 403 });
  const { access } = await readTokens();
  if (access) {
    await fetch(`${apiUrl()}/auth/logout`, {
      method: "POST",
      headers: { authorization: `Bearer ${access}` },
      cache: "no-store",
    }).catch(() => null);
  }
  await clearTokens();
  return NextResponse.json({ ok: true });
}
