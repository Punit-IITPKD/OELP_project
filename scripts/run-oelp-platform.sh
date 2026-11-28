#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT_DIR"

export PYTHONPATH="$ROOT_DIR${PYTHONPATH:+:$PYTHONPATH}"
export OELP_HOSTED_MODE=1
export PC_DISABLE_DOTENV=1

uv run --no-project --python 3.11 --with-requirements requirements-ci.txt \
  alembic upgrade head

exec process-compose \
  --config "$ROOT_DIR/process-compose.yaml" \
  --no-server \
  --ordered-shutdown \
  --tui=false \
  up
