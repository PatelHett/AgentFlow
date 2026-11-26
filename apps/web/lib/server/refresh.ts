import { apiUrl, isTokenPair, type TokenPair } from "@/lib/server/session";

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
 * Single-flight refresh, shared by every BFF route. Refresh tokens rotate, so parallel requests
 * that all saw a 401 with the same refresh token must share one call: a second use of a rotated
 * token would be refused (or revoke the session). A successful result is remembered briefly for
 * requests that read the old cookie before the browser received the new one.
 */
export function refresh(refreshToken: string): Promise<TokenPair | null> {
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
