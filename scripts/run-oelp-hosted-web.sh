#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT_DIR"

export VITE_OELP_HOSTED_MODE=1

# Hosted browser tests use a private, disposable store on their isolated runner.
# An explicitly configured provider takes precedence for other hosted runs.
if [[ "${CI:-}" == true && "${PLATFORM_TEST_DATABASE:-}" == 1 && -z "${OELP_STORAGE_PROVIDER:-}" ]]; then
  export OELP_STORAGE_PROVIDER=filesystem
  OELP_STORAGE_DIRECTORY="$(mktemp -d "${RUNNER_TEMP:-${TMPDIR:-/tmp}}/oelp-browser-storage.XXXXXX")"
  export OELP_STORAGE_DIRECTORY
fi

WORKER_PID=
if [[ -n "${APP_DATABASE_URL:-}" && -n "${WORKER_DATABASE_URL:-}" ]]; then
  bash "$ROOT_DIR/scripts/run-oelp-worker.sh" &
  WORKER_PID=$!
else
  echo "Phase 10 worker is disabled: APP_DATABASE_URL and WORKER_DATABASE_URL are both required." >&2
fi

cleanup() {
  if [[ -n "$WORKER_PID" ]]; then
    kill "$WORKER_PID" 2>/dev/null || true
    wait "$WORKER_PID" 2>/dev/null || true
  fi
}
trap cleanup EXIT INT TERM

bash "$ROOT_DIR/scripts/run-oelp-web.sh"
