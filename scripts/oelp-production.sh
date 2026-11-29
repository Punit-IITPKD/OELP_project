#!/usr/bin/env bash
# Separate production operations. The caller chooses an authorized environment.
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."
case "${1:-}" in
  db) module=api.platform.provisioning ;;
  secrets) module=api.platform.runtime_config ;;
  readiness) module=api.platform.readiness ;;
  operator) module=api.platform.source_review ;;
  maintenance) module=api.platform.maintenance ;;
  smoke-analysis) module=api.platform.operational_smoke ;;
  *) printf '%s\n' 'Usage: bash scripts/oelp-production.sh [db|secrets|readiness|operator|maintenance|smoke-analysis] ...' >&2; exit 2 ;;
esac
shift
exec uv run --no-project --python 3.11 --with-requirements requirements-ci.txt python -m "$module" "$@"

