#!/usr/bin/env bash
# Dependency, secret and configuration scans (ADR-018). Run by `make security` and `make ci`.
#
#   pip-audit   Python dependencies (uv.lock) against the PyPI/OSV advisory database
#   pnpm audit  JavaScript dependencies (pnpm-lock.yaml) against the npm advisory database
#   gitleaks    committed secrets (working tree, tracked and untracked files, not ignored ones)
#   trivy fs    HIGH/CRITICAL vulnerabilities, secrets and Dockerfile/compose misconfigurations
#
# All tools are pinned (versions; container images also by digest) and the container tools run via
# `docker run`, nothing is installed on the host. Every scanner needs the network to fetch its
# advisory database; if one cannot, the script exits 2 ("blocked") instead of reporting success.
# Triage and ignore policy: docs/runbooks/vulnerability-triage.md.
set -euo pipefail
cd "$(dirname "$0")/../.."

PIP_AUDIT=pip-audit==2.9.0
TRIVY=aquasec/trivy:0.69.3@sha256:bcc376de8d77cfe086a917230e818dc9f8528e3c852f7b1aff648949b6258d1c
SECRET_SCANNER=ghcr.io/gitleaks/gitleaks:v8.28.0@sha256:cdbb7c955abce02001a9f6c9f602fb195b7fadc1e812065883f695d1eeaba854
CACHE_VOLUME=agentflow-trivy-cache

work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT
failures=0
blocked=0

step() { printf '\n== %s\n' "$1"; }

# --- Python dependencies ------------------------------------------------------------------------
step "pip-audit ($PIP_AUDIT)"
uv export --frozen --all-packages --no-emit-workspace --no-hashes --format requirements-txt \
  -o "$work/requirements.txt" >/dev/null 2>&1
ignores=()
while read -r id _; do
  [[ -z "$id" || "$id" == \#* ]] && continue
  ignores+=(--ignore-vuln "$id")
done < security/pip-audit-ignore.txt
set +e
uvx "$PIP_AUDIT" -r "$work/requirements.txt" --no-deps --disable-pip --progress-spinner off \
  ${ignores[@]+"${ignores[@]}"} 2>"$work/pip-audit.err"
code=$?
set -e
if [[ $code -eq 1 ]]; then failures=$((failures + 1)); fi
if [[ $code -gt 1 ]]; then cat "$work/pip-audit.err"; blocked=$((blocked + 1)); fi

# --- JavaScript dependencies --------------------------------------------------------------------
step "pnpm audit (high and critical)"
set +e
pnpm audit --audit-level high >"$work/pnpm-audit.out" 2>&1
code=$?
set -e
cat "$work/pnpm-audit.out"
if [[ $code -ne 0 ]]; then
  if grep -qiE 'ENOTFOUND|ECONN|ETIMEDOUT|network|fetch failed' "$work/pnpm-audit.out"; then
    blocked=$((blocked + 1))
  else
    failures=$((failures + 1))
  fi
fi

# --- Files to scan: tracked plus untracked-but-not-ignored (what a commit would contain) --------
mkdir -p "$work/tree"
git ls-files -z --cached --others --exclude-standard | tar --null -T - -cf - 2>/dev/null |
  tar -xf - -C "$work/tree"

# --- Secrets ------------------------------------------------------------------------------------
step "gitleaks (secret scan)"
set +e
docker run --rm -v "$work/tree:/repo:ro" "$SECRET_SCANNER" dir /repo --redact --no-banner \
  --config /repo/.gitleaks.toml --exit-code 1
code=$?
set -e
if [[ $code -eq 1 ]]; then failures=$((failures + 1)); fi
if [[ $code -gt 1 ]]; then blocked=$((blocked + 1)); fi

# --- Vulnerabilities, secrets and misconfiguration in the source tree ----------------------------
step "trivy fs"
set +e
docker run --rm -v "$work/tree:/src:ro" -v "$CACHE_VOLUME:/root/.cache" "$TRIVY" fs \
  --scanners vuln,secret,misconfig --severity HIGH,CRITICAL --exit-code 1 --no-progress \
  --ignorefile /src/.trivyignore /src 2>"$work/trivy.err"
code=$?
set -e
if [[ $code -eq 1 ]]; then failures=$((failures + 1)); fi
if [[ $code -gt 1 ]]; then tail -5 "$work/trivy.err"; blocked=$((blocked + 1)); fi

echo
if [[ $failures -gt 0 ]]; then echo "security scan FAILED ($failures scanner(s) reported findings)"; exit 1; fi
if [[ $blocked -gt 0 ]]; then echo "security scan BLOCKED ($blocked scanner(s) could not run: network?)"; exit 2; fi
echo "security scan passed"
