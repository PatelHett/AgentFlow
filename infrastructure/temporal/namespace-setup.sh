#!/bin/sh
# Wait for the Temporal frontend, then create the default namespace if missing.
set -eu
ADDR="${TEMPORAL_ADDRESS:-temporal:7233}"
NS="${TEMPORAL_NAMESPACE:-default}"
i=0
until temporal operator cluster health --address "$ADDR" >/dev/null 2>&1; do
  i=$((i + 1))
  [ "$i" -gt 60 ] && { echo "Temporal not healthy at $ADDR" >&2; exit 1; }
  sleep 2
done
if temporal operator namespace describe --address "$ADDR" --namespace "$NS" >/dev/null 2>&1; then
  echo "namespace $NS exists"
else
  temporal operator namespace create --address "$ADDR" --namespace "$NS" --retention 72h
fi
