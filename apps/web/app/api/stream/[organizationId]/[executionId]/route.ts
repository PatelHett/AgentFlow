import { NextResponse, type NextRequest } from "next/server";

import { refresh } from "@/lib/server/refresh";
import {
  apiUrl,
  clearTokens,
  forwardedHeaders,
  readTokens,
  sameOrigin,
  storeTokens,
} from "@/lib/server/session";

/**
 * The live event stream of one Execution (ADR-032), streamed through to the browser.
 *
 * The general BFF proxy buffers whole responses, so a Server-Sent Events stream cannot use it.
 * This route authenticates to the API with the session's bearer header, which the API's stream
 * endpoint accepts; no stream token exists, so none can appear in a URL, a log or a history entry.
 * Only the resume position (`last_event_id`, digits only) is forwarded from the query string.
 * The API still enforces membership, role, per-user and per-organization stream limits and rate
 * limits (the client address is forwarded as everywhere in the BFF); this route adds the origin
 * check, UUID validation and the one-time token refresh, and exposes only GET.
 */
export const dynamic = "force-dynamic";
export const runtime = "nodejs";

const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

interface Context {
  params: Promise<{ organizationId: string; executionId: string }>;
}

function open(request: NextRequest, url: string, token: string | undefined): Promise<Response> {
  const headers: Record<string, string> = {
    accept: "text/event-stream",
    ...forwardedHeaders(request),
  };
  if (token) headers["authorization"] = `Bearer ${token}`;
  // The browser's abort (navigation, unmount) closes the upstream stream and frees its slot.
  return fetch(url, { headers, cache: "no-store", signal: request.signal });
}

export async function GET(request: NextRequest, { params }: Context): Promise<Response> {
  const { organizationId, executionId } = await params;
  if (!UUID.test(organizationId) || !UUID.test(executionId)) {
    return NextResponse.json({ detail: "not found" }, { status: 404 });
  }
  if (!sameOrigin(request)) {
    return NextResponse.json({ detail: "forbidden" }, { status: 403 });
  }
  const resume = request.nextUrl.searchParams.get("last_event_id");
  const query = resume !== null && /^\d{1,18}$/.test(resume) ? `?last_event_id=${resume}` : "";
  const url = `${apiUrl()}/organizations/${organizationId}/executions/${executionId}/stream${query}`;
  const { access, refresh: refreshToken } = await readTokens();

  let upstream: Response;
  try {
    upstream = await open(request, url, access);
    if (upstream.status === 401 && refreshToken) {
      const tokens = await refresh(refreshToken);
      if (tokens) {
        await storeTokens(tokens);
        upstream = await open(request, url, tokens.access_token);
      } else {
        await clearTokens();
      }
    }
  } catch {
    return NextResponse.json({ detail: "The API is unreachable" }, { status: 502 });
  }

  if (!upstream.ok || upstream.body === null) {
    // Never relay the upstream body: only the status (and a rate limit's Retry-After).
    const headers: Record<string, string> = {};
    const retryAfter = upstream.headers.get("retry-after");
    if (retryAfter !== null && (upstream.status === 429 || upstream.status === 503)) {
      headers["retry-after"] = retryAfter;
    }
    return NextResponse.json(
      { detail: "stream unavailable" },
      { status: upstream.status, headers },
    );
  }
  const headers: Record<string, string> = {
    "content-type": "text/event-stream",
    "cache-control": "no-cache, no-transform",
    "x-accel-buffering": "no",
  };
  const traceId = upstream.headers.get("x-trace-id");
  if (traceId !== null) headers["x-trace-id"] = traceId;
  return new Response(upstream.body, { status: 200, headers });
}
