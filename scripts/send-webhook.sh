#!/usr/bin/env bash
# Sign a JSON body and POST it to an AgentFlow webhook (ADR-028). Local testing only: it needs
# nothing but bash, openssl and curl, and talks to whatever URL you give it (your own API).
#
# usage: send-webhook.sh <url> <secret> '<json body>' [idempotency-key]
#   or:  WEBHOOK_URL=... WEBHOOK_SECRET=... send-webhook.sh '<json body>' [idempotency-key]
#
# The scheme: sign "<unix timestamp>.<raw body>" with HMAC-SHA256, keyed with the secret string,
# and send the timestamp and "v1=<hex digest>" in X-AgentFlow-Timestamp / X-AgentFlow-Signature.
# Optional environment: WEBHOOK_TIMESTAMP overrides the timestamp (to try a stale request),
# WEBHOOK_CONTENT_TYPE overrides the content type (to try a 415).
set -euo pipefail

if [ -n "${WEBHOOK_URL:-}" ] && [ -n "${WEBHOOK_SECRET:-}" ]; then
  URL="$WEBHOOK_URL"; SECRET="$WEBHOOK_SECRET"; BODY="${1:?usage: see the header of this script}"; KEY="${2:-}"
else
  URL="${1:?usage: send-webhook.sh <url> <secret> '<json body>' [idempotency-key]}"
  SECRET="${2:?missing secret}"; BODY="${3:?missing body}"; KEY="${4:-}"
fi

TS="${WEBHOOK_TIMESTAMP:-$(date +%s)}"
SIG=$(printf '%s.%s' "$TS" "$BODY" | openssl dgst -sha256 -hmac "$SECRET" -hex | sed 's/^.* //')

# --data-binary sends exactly the bytes that were signed (no re-encoding, no newline stripping).
curl -sS -i -X POST "$URL" \
  -H "Content-Type: ${WEBHOOK_CONTENT_TYPE:-application/json}" \
  -H "X-AgentFlow-Timestamp: $TS" \
  -H "X-AgentFlow-Signature: v1=$SIG" \
  ${KEY:+-H "Idempotency-Key: $KEY"} \
  --data-binary "$BODY"
echo
