#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT_DIR"

export PYTHONPATH="$ROOT_DIR${PYTHONPATH:+:$PYTHONPATH}"
export OELP_HOSTED_MODE=1
export PC_DISABLE_DOTENV=1

# This supervisor is a runtime-only entry point. Provision and migrate separately.
for variable in DATABASE_URL REPLIT_DB_URL OELP_ADMIN_DATABASE_URL MIGRATION_DATABASE_URL PHASE104_OPERATOR_DATABASE_URL; do
  if [[ -n "${!variable:-}" ]]; then
    printf 'Runtime supervisor cannot inherit %s.\n' "$variable" >&2
    exit 2
  fi
done

# Migrate separately using the restricted migration profile before starting.
exec process-compose \
  --config "$ROOT_DIR/process-compose.yaml" \
  --no-server \
  --ordered-shutdown \
  --tui=false \
  up
