import { NextResponse } from "next/server";

import {
  apiUrl,
  clearTokens,
  isTokenPair,
  readTokens,
  sameOrigin,
  storeTokens,
} from "@/lib/server/session";

const EMAIL = /^[^\s:@]+@[^\s:@]+\.[^\s:@]+$/;

/** Log in. Only the dev identity provider exists (ADR-004): the credential is `dev:<email>`. */
export async function POST(request: Request): Promise<NextResponse> {
  if (!sameOrigin(request)) return NextResponse.json({ detail: "forbidden" }, { status: 403 });
  const body = (await request.json().catch(() => null)) as { email?: unknown } | null;
  const email = typeof body?.email === "string" ? body.email.trim() : "";
  if (!EMAIL.test(email) || email.length > 254) {
    return NextResponse.json({ detail: "Enter a valid email address" }, { status: 400 });
  }
  const upstream = await fetch(`${apiUrl()}/auth/login`, {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify({ credential: `dev:${email}` }),
    cache: "no-store",
  }).catch(() => null);
  if (upstream === null) {
    return NextResponse.json({ detail: "The API is unreachable" }, { status: 502 });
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
