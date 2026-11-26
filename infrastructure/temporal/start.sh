#!/bin/sh
# Render the Temporal config template with credentials from the environment, then start the
# server via the image's own entrypoint. The loader does not expand env vars itself, and values
# are replaced literally and YAML-quoted so special characters in passwords are safe.
set -eu
# Docker secrets: read the password from a file when it is not in the environment (ADR-018).
if [ -z "${POSTGRES_PASSWORD:-}" ] && [ -n "${POSTGRES_PASSWORD_FILE:-}" ]; then
  POSTGRES_PASSWORD="$(cat "$POSTGRES_PASSWORD_FILE")"
  export POSTGRES_PASSWORD
fi
: "${POSTGRES_USER:?}" "${POSTGRES_PASSWORD:?}"
CONFIG_ROOT=/tmp/temporal
mkdir -p "$CONFIG_ROOT/config"
awk '
  function quote(v) { gsub(/\\/, "\\\\", v); gsub(/"/, "\\\"", v); return "\"" v "\"" }
  function rep(s, find, with,   out, i) {
    out = ""
    while ((i = index(s, find)) > 0) { out = out substr(s, 1, i - 1) with; s = substr(s, i + length(find)) }
    return out s
  }
  {
    $0 = rep($0, "@POSTGRES_USER@", quote(ENVIRON["POSTGRES_USER"]))
    $0 = rep($0, "@POSTGRES_PASSWORD@", quote(ENVIRON["POSTGRES_PASSWORD"]))
    print
  }
' /templates/docker.yaml.tmpl > "$CONFIG_ROOT/config/docker.yaml"
export TEMPORAL_ROOT="$CONFIG_ROOT" TEMPORAL_CONFIG_DIR=config TEMPORAL_ENVIRONMENT=docker
exec /etc/temporal/entrypoint.sh
