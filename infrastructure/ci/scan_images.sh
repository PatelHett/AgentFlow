#!/usr/bin/env bash
# Scan the built production images with Trivy (HIGH/CRITICAL, OS packages and libraries).
# Run after `docker compose ... build` (see `make prod-images`). Exit codes as in security.sh.
set -euo pipefail

TRIVY=aquasec/trivy:0.69.3@sha256:bcc376de8d77cfe086a917230e818dc9f8528e3c852f7b1aff648949b6258d1c
CACHE_VOLUME=agentflow-trivy-cache
if [[ $# -gt 0 ]]; then
  IMAGES=("$@")
else
  IMAGES=(agentflow-api:prod agentflow-worker:prod agentflow-web:prod)
fi

cd "$(dirname "$0")/../.."
work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT
failures=0
blocked=0
for image in "${IMAGES[@]}"; do
  printf '\n== trivy image %s\n' "$image"
  archive="$work/$(echo "$image" | tr '/:' '__').tar"
  docker save -o "$archive" "$image"
  set +e
  docker run --rm -v "$work:/images:ro" -v "$PWD/.trivyignore:/.trivyignore:ro" \
    -v "$CACHE_VOLUME:/root/.cache" "$TRIVY" image --input "/images/$(basename "$archive")" \
    --severity HIGH,CRITICAL --exit-code 1 --no-progress --ignore-unfixed \
    --ignorefile /.trivyignore 2>"$work/err"
  code=$?
  set -e
  if [[ $code -eq 1 ]]; then failures=$((failures + 1)); fi
  if [[ $code -gt 1 ]]; then tail -5 "$work/err"; blocked=$((blocked + 1)); fi
  rm -f "$archive"
done
if [[ $failures -gt 0 ]]; then echo "image scan FAILED"; exit 1; fi
if [[ $blocked -gt 0 ]]; then echo "image scan BLOCKED (could not run: network?)"; exit 2; fi
echo "image scan passed"
