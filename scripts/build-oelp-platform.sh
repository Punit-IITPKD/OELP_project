#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT_DIR"

export PYTHONPATH="$ROOT_DIR${PYTHONPATH:+:$PYTHONPATH}"
export PORT="${PORT:-5000}"
export BASE_PATH="${BASE_PATH:-/}"
export OELP_HOSTED_MODE=1
export VITE_OELP_HOSTED_MODE=1
# Git Bash otherwise translates the frontend URL base into a Windows path.
export MSYS2_ENV_CONV_EXCL="${MSYS2_ENV_CONV_EXCL:+${MSYS2_ENV_CONV_EXCL};}BASE_PATH"

pnpm --filter @workspace/oelp-customer-intelligence run build
