import { NextResponse, type NextRequest } from "next/server";

import { refresh } from "@/lib/server/refresh";
import {
  apiUrl,
  bodyTooLarge,
  clearTokens,
  forwardedHeaders,
  readTokens,
  sameOrigin,
  storeTokens,
} from "@/lib/server/session";

/**
 * Start connecting a personal mailbox (ADR-033). The generic proxy drops `Set-Cookie`, but the
 * API protects the OAuth flow with a browser-binding cookie (login CSRF defence). This route
 * relays that one cookie, re-scoped to this app's callback route, so the browser that clicked
 * "Connect Gmail" is the one that can finish the flow.
 */
const PROVIDERS = new Set(["gmail"]);
const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
const BINDING_COOKIE = /^af_oauth_[0-9a-f]{16}$/;

interface Context {
  params: Promise<{ provider: string }>;
}

function bindingFrom(upstream: Response): { name: string; value: string; maxAge: number } | null {
  for (const header of upstream.headers.getSetCookie()) {
    const [pair = "", ...attributes] = header.split(";").map((part) => part.trim());
    const separator = pair.indexOf("=");
    const name = pair.slice(0, separator);
    if (!BINDING_COOKIE.test(name)) continue;
    const maxAge = attributes.find((a) => a.toLowerCase().startsWith("max-age="));
    return {
      name,
      value: pair.slice(separator + 1),
      maxAge: maxAge === undefined ? 600 : Number(maxAge.slice("max-age=".length)) || 600,
    };
  }
  return null;
}

export async function POST(request: NextRequest, { params }: Context): Promise<Response> {
  const { provider } = await params;
  if (!PROVIDERS.has(provider)) {
    return NextResponse.json({ detail: "not found" }, { status: 404 });
  }
  if (!sameOrigin(request)) return NextResponse.json({ detail: "forbidden" }, { status: 403 });
  if (bodyTooLarge(request)) {
    return NextResponse.json({ detail: "request too large" }, { status: 413 });
  }
  const input = (await request.json().catch(() => null)) as {
    organization_id?: unknown;
    reauthorize?: unknown;
  } | null;
  const organizationId = input?.organization_id;
  const reauthorize = input?.reauthorize;
  if (
    typeof organizationId !== "string" ||
    !UUID.test(organizationId) ||
    (reauthorize !== undefined && (typeof reauthorize !== "string" || !UUID.test(reauthorize)))
  ) {
    return NextResponse.json({ detail: "invalid request" }, { status: 422 });
  }
  const query = reauthorize === undefined ? "" : `?reauthorize=${reauthorize}`;
  const target = `${apiUrl()}/organizations/${organizationId}/integrations/${provider}/connect${query}`;
  const send = (token: string | undefined) =>
    fetch(target, {
      method: "POST",
      headers: {
        accept: "application/json",
        ...forwardedHeaders(request),
        ...(token ? { authorization: `Bearer ${token}` } : {}),
      },
      cache: "no-store",
    });

  const { access, refresh: refreshToken } = await readTokens();
  let upstream: Response;
  try {
    upstream = await send(access);
    if (upstream.status === 401 && refreshToken) {
      const tokens = await refresh(refreshToken);
      if (tokens) {
        await storeTokens(tokens);
        upstream = await send(tokens.access_token);
      } else {
        await clearTokens();
      }
    }
  } catch {
    return NextResponse.json({ detail: "The API is unreachable" }, { status: 502 });
  }
  const response = new NextResponse(await upstream.text(), {
    status: upstream.status,
    headers: { "content-type": upstream.headers.get("content-type") ?? "application/json" },
  });
  response.headers.set("cache-control", "no-store");
  const binding = upstream.ok ? bindingFrom(upstream) : null;
  if (binding) {
    response.cookies.set(binding.name, binding.value, {
      httpOnly: true,
      sameSite: "lax", // Google's redirect is a top-level GET, so Lax still sends it
      secure:
        (process.env["COOKIE_SECURE"] ?? String(process.env.NODE_ENV === "production")) === "true",
      path: `/api/integrations/${provider}/callback`,
      maxAge: binding.maxAge,
    });
  }
  return response;
}
