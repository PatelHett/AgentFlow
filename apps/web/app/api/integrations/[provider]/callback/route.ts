import { NextResponse, type NextRequest } from "next/server";

import { apiUrl, forwardedHeaders } from "@/lib/server/session";

/**
 * Where Google sends the browser back (ADR-033). The redirect URI an Admin pastes into Google
 * Cloud Console points here, on the app's one public origin. This route hands `state` and `code`
 * to the API together with the browser-binding cookie, then sends the person to their connections
 * page with a success or error status. It never shows raw JSON, and no token or code is echoed.
 */
const PROVIDERS = new Set(["gmail"]);
const BINDING_COOKIE = /^af_oauth_[0-9a-f]{16}$/;
const CONNECTIONS_PAGE = "/settings/connections";

interface Context {
  params: Promise<{ provider: string }>;
}

function destination(request: NextRequest, query: string): string {
  const base = process.env["PUBLIC_ORIGIN"] || request.nextUrl.origin;
  return new URL(`${CONNECTIONS_PAGE}?${query}`, base).toString();
}

/** A short, fixed code for the page: nothing from the API's body or Google reaches the URL. */
function errorCode(status: number): string {
  if (status === 402) return "plan_limit";
  if (status === 503) return "not_configured";
  if (status === 409) return "reconnect_required";
  if (status === 429) return "rate_limited";
  return "invalid_authorization";
}

export async function GET(request: NextRequest, { params }: Context): Promise<Response> {
  const { provider } = await params;
  if (!PROVIDERS.has(provider)) {
    return NextResponse.json({ detail: "not found" }, { status: 404 });
  }
  const search = request.nextUrl.searchParams;
  const state = search.get("state");
  const code = search.get("code");
  const providerError = search.get("error");
  const bindings = request.cookies
    .getAll()
    .filter((cookie) => BINDING_COOKIE.test(cookie.name))
    .map((cookie) => `${cookie.name}=${cookie.value}`);

  let outcome: string;
  if (!state) {
    outcome = "error=invalid_authorization";
  } else {
    const forwarded = new URLSearchParams({ state });
    if (code) forwarded.set("code", code);
    if (providerError) forwarded.set("error", providerError);
    try {
      const upstream = await fetch(`${apiUrl()}/integrations/${provider}/callback?${forwarded}`, {
        headers: {
          accept: "application/json",
          ...forwardedHeaders(request),
          ...(bindings.length > 0 ? { cookie: bindings.join("; ") } : {}),
        },
        redirect: "manual",
        cache: "no-store",
      });
      outcome = upstream.ok
        ? `connected=${provider}`
        : `error=${providerError === "access_denied" ? "access_denied" : errorCode(upstream.status)}`;
    } catch {
      outcome = "error=unreachable";
    }
  }
  const response = NextResponse.redirect(destination(request, outcome), 303);
  response.headers.set("cache-control", "no-store");
  response.headers.set("referrer-policy", "no-referrer");
  for (const name of request.cookies.getAll().map((c) => c.name)) {
    if (BINDING_COOKIE.test(name)) {
      response.cookies.set(name, "", { path: `/api/integrations/${provider}/callback`, maxAge: 0 });
    }
  }
  return response;
}
